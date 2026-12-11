/* VIST LMS — shared admin page bootstrap.
 *
 * Every admin page includes this before its own page-specific script.
 * It handles the one thing every admin page needs identically: confirm
 * the session is a valid ADMIN session, reveal the shell, wire the
 * drawer + logout button, then fire a `vistadmin:ready` event so the
 * page's own script can load its own data. Centralizing this here means
 * a fix (like the [hidden] CSS bug) only ever needs to happen once.
 */
window.VistAdmin = (function () {
  "use strict";

  // =========================================================================
  // Network activity. Every page loads its data through fetchJson, so this is the
  // one place that makes "the system is working" visible everywhere:
  //   * a thin progress bar at the top of the screen while anything is loading
  //   * skeleton rows in every table on its first load
  //   * a spinner on the button you just pressed (which also blocks double-clicks)
  //   * a "still working" note when something is slow
  //   * plain messages when the network fails or the server does not answer
  // =========================================================================
  const root = document.documentElement;
  const SLOW_AFTER_MS = 8000;        // say something only if a single request has really been waiting this long
  const net = { pending: 0, inflight: new Map(), nextId: 1, idleTimer: null, refreshTimer: null, watcher: null, dismissed: false, lastClick: null, busyButtons: [] };

  function ensureNetUi() {
    if (document.getElementById("net-progress") || !document.body) return;
    const bar = document.createElement("div");
    bar.id = "net-progress";
    bar.setAttribute("aria-hidden", "true");
    bar.innerHTML = "<span></span>";
    document.body.appendChild(bar);
    const note = document.createElement("div");
    note.id = "net-slow";
    note.setAttribute("role", "status");
    note.hidden = true;
    note.innerHTML = '<span id="net-slow-text"></span><button type="button" id="net-slow-close" aria-label="Dismiss">\u00d7</button>';
    document.body.appendChild(note);
    document.getElementById("net-slow-close").addEventListener("click", function () { net.dismissed = true; note.hidden = true; });
  }

  // "/api/v1/academics/allocation-overview?term=x" -> "academics/allocation-overview"
  function shortName(url) {
    return String(url || "").split("?")[0].replace(/^.*\/api\/v1\//, "").replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, "\u2026");
  }

  // Runs once a second while anything is loading. The note shows ONLY while a request is genuinely still
  // waiting (and hides again the moment none is), so it can never linger over a page whose data has arrived.
  function watchSlow() {
    const note = document.getElementById("net-slow");
    if (!note) return;
    let oldest = null;
    net.inflight.forEach(function (r) { if (!oldest || r.t < oldest.t) oldest = r; });
    const age = oldest ? Date.now() - oldest.t : 0;
    if (!oldest || age < SLOW_AFTER_MS) { note.hidden = true; return; }
    if (!oldest.warned) {
      oldest.warned = true;
      console.warn("[slow request] " + shortName(oldest.url) + " has been waiting " + Math.round(age / 1000) + "s");
    }
    document.getElementById("net-slow-text").textContent = "Still working\u2026 " + shortName(oldest.url) + " is taking longer than usual (" + Math.round(age / 1000) + " s).";
    note.hidden = net.dismissed;
  }

  function netStart(url, method) {
    ensureNetUi();
    const id = net.nextId++;
    net.inflight.set(id, { url: url, t: Date.now(), warned: false });
    net.pending = net.inflight.size;
    clearTimeout(net.idleTimer);
    if (net.pending === 1) {
      clearTimeout(net.refreshTimer);
      clearInterval(net.watcher);
      root.classList.remove("net-done");
      root.classList.add("net-busy");
      // Only tables that stay busy for a moment are dimmed, so quick refreshes never flicker.
      net.refreshTimer = setTimeout(function () { if (net.pending > 0) root.classList.add("net-refreshing"); }, 350);
      net.watcher = setInterval(watchSlow, 1000);
    }
    // The button that was just pressed gets a spinner (after a beat, so instant replies never flash).
    // The spinner belongs to THIS request: it stops the moment this request is answered, even if
    // something else on the page (a slow list, a background refresh) is still loading.
    const lc = net.lastClick;
    if (lc && Date.now() - lc.t < 800) {
      net.lastClick = null;
      net.inflight.get(id).btn = lc.el;
      if (net.busyButtons.indexOf(lc.el) === -1) net.busyButtons.push(lc.el);
      // Saving something: the button is locked AT ONCE (not after the spinner delay), so a
      // double click or a second tap cannot send it twice.
      if (method && method !== "GET" && !lc.el.disabled) {
        lc.el.disabled = true;
        lc.el.setAttribute("data-net-locked", "1");
        lc.el.setAttribute("aria-busy", "true");
      }
      setTimeout(function () { if (buttonBusy(lc.el)) lc.el.classList.add("is-loading"); }, 200);
    }
    return id;
  }

  function buttonBusy(el) {
    let busy = false;
    net.inflight.forEach(function (r) { if (r.btn === el) busy = true; });
    return busy;
  }

  function unlock(el) {
    if (el.getAttribute("data-net-locked")) {
      el.disabled = false;
      el.removeAttribute("data-net-locked");
      el.removeAttribute("aria-busy");
    }
  }

  function releaseButton(el) {
    if (!el || buttonBusy(el)) return;
    unlock(el);
    el.classList.remove("is-loading");
    net.busyButtons = net.busyButtons.filter(function (b) { return b !== el; });
  }

  function netFinish() {
    if (net.inflight.size > 0) return;
    clearTimeout(net.refreshTimer);
    clearInterval(net.watcher);
    net.dismissed = false;
    root.classList.remove("net-busy", "net-refreshing");
    root.classList.add("net-done");
    setTimeout(function () { root.classList.remove("net-done"); }, 500);
    const note = document.getElementById("net-slow");
    if (note) note.hidden = true;
    net.busyButtons.forEach(function (el) { el.classList.remove("is-loading"); unlock(el); });
    net.busyButtons = [];
    clearSkeletons();
  }

  function netDone(id) {
    const entry = net.inflight.get(id);
    net.inflight.delete(id);
    if (entry && entry.btn) releaseButton(entry.btn);
    net.pending = net.inflight.size;
    if (net.pending === 0) {
      // A short grace period: pages that load in steps start the next request immediately,
      // and the indicator should not blink off and on between the steps.
      clearTimeout(net.idleTimer);
      net.idleTimer = setTimeout(netFinish, 120);
    } else {
      watchSlow();      // the slow one may have just finished: update (hide) the note right away
    }
  }

  document.addEventListener("click", function (e) {
    const btn = e.target.closest && e.target.closest("button, input[type=submit]");
    if (btn && !btn.closest("[data-tab], .portal-tab, .tt-daytab, .seg, summary, .chip-x")) net.lastClick = { el: btn, t: Date.now() };
  }, true);
  document.addEventListener("submit", function (e) {
    const btn = e.target.querySelector && e.target.querySelector("button[type=submit], input[type=submit], button:not([type])");
    if (btn) net.lastClick = { el: btn, t: Date.now() };
  }, true);

  // ---- Skeleton rows: a table that is about to fill shows placeholder rows instead of a blank space ----
  function insertSkeletons(scope) {
    (scope || document).querySelectorAll("table.dash-table, table.tk-table").forEach(function (table) {
      if (table.classList.contains("no-skeleton") || table.closest("[hidden], dialog:not([open])")) return;
      const tbody = table.tBodies[0];
      if (!tbody || tbody.children.length) return;
      const cols = table.querySelectorAll("thead th").length || 1;
      let rows = "";
      for (let i = 0; i < 4; i++) {
        rows += '<tr class="skeleton-row" data-skeleton="1"><td colspan="' + cols + '"><div class="skeleton-line" style="width:' + (62 + ((i * 17) % 34)) + '%"></div></td></tr>';
      }
      tbody.innerHTML = rows;
      table.setAttribute("aria-busy", "true");
      // The moment the page puts real rows in, the placeholders go.
      new MutationObserver(function (_m, obs) {
        const real = Array.prototype.some.call(tbody.children, function (c) { return !c.hasAttribute("data-skeleton"); });
        if (real) {
          tbody.querySelectorAll("[data-skeleton]").forEach(function (r) { r.remove(); });
          table.removeAttribute("aria-busy");
          obs.disconnect();
        }
      }).observe(tbody, { childList: true });
    });
  }

  function clearSkeletons() {
    document.querySelectorAll("tr[data-skeleton]").forEach(function (r) { r.remove(); });
    document.querySelectorAll("table[aria-busy]").forEach(function (t) { t.removeAttribute("aria-busy"); });
  }

  // Dialogs sit above the page, so they carry their own thin progress bar and skeletons.
  if (window.HTMLDialogElement && !HTMLDialogElement.prototype.__vistPatched) {
    const originalShowModal = HTMLDialogElement.prototype.showModal;
    HTMLDialogElement.prototype.showModal = function () {
      if (!this.querySelector(":scope > .dlg-progress")) {
        const bar = document.createElement("div");
        bar.className = "dlg-progress";
        bar.setAttribute("aria-hidden", "true");
        bar.innerHTML = "<span></span>";
        this.insertBefore(bar, this.firstChild);
      }
      const dialog = this;
      setTimeout(function () { if (net.pending > 0) insertSkeletons(dialog); }, 40);
      return originalShowModal.apply(this, arguments);
    };
    HTMLDialogElement.prototype.__vistPatched = true;
  }

  async function fetchJson(url, options) {
    const opts = Object.assign({ credentials: "include" }, options || {});
    const quiet = !!opts.quiet;       // background refreshes stay silent: no progress bar, no spinners
    delete opts.quiet;
    const isUpload = typeof FormData !== "undefined" && opts.body instanceof FormData;
    const controller = new AbortController();
    if (!opts.signal) opts.signal = controller.signal;
    // Never leave a screen waiting forever if the server stops answering.
    const timer = setTimeout(function () { controller.abort(); }, isUpload ? 300000 : 60000);
    const method = String(opts.method || "GET").toUpperCase();
    const reqId = quiet ? 0 : netStart(url, method);
    try {
      let resp = await fetch(url, opts);
      // The sign-in pass lasts 15 minutes and is renewed in the background. If it ran out
      // while someone was typing, renew it and send the same request again, so nothing is lost.
      if (resp.status === 401 && String(url).indexOf("/api/v1/auth/") === -1) {
        if (viewWasOpen()) { viewEnded(); return { ok: false, status: 401, body: null }; }
        if (await renewSession()) {
          resp = await fetch(url, opts);
        }
        if (resp.status === 401) sessionEnded();
      }
      let body = null;
      try {
        body = await resp.json();
      } catch (e) {
        body = null;
      }
      if (!resp.ok) {
        body = normaliseError(resp.status, body);
        if (method === "GET" && !quiet && resp.status >= 500) loadProblem(url, body);
      }
      return { ok: resp.ok, status: resp.status, body: body, headers: resp.headers };
    } catch (err) {
      if (method === "GET" && !quiet) loadProblem(url, null);
      // Status 0 = we never got an answer. Pages already show error.message, so they now say something useful.
      const timedOut = !!(err && err.name === "AbortError");
      return {
        ok: false,
        status: 0,
        body: { error: {
          code: timedOut ? "TIMEOUT" : "NETWORK",
          message: timedOut
            ? (method === "GET"
              ? "The server took too long to respond. Please try again."
              : "The server did not answer in time. It may still have saved this, so refresh the page and check before trying again.")
            : (method === "GET"
              ? "Can't reach the server. Check your internet connection and try again."
              : "Can't reach the server, so this was probably not saved. Check your internet connection, refresh the page and check before trying again."),
        } },
      };
    } finally {
      clearTimeout(timer);
      if (!quiet) netDone(reqId);
    }
  }

  // Every error, whatever produced it, comes back as {error: {code, message}}. FastAPI's own
  // field checks ({detail: [{loc, msg}]}) are turned into one plain sentence here.
  const FIELD_WORDS = { amount: "Amount", paid_on: "Payment date", reference: "Reference", reason: "Reason", note: "Note", cnic: "CNIC", contact_no: "Phone number" };
  function plainField(loc) {
    const name = String((loc || []).filter(function (x) { return x !== "body" && x !== "query" && x !== "path" && typeof x === "string"; }).pop() || "");
    return FIELD_WORDS[name] || (name ? name.replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); }) : "A value");
  }
  function plainMsg(m) {
    return String(m || "is not valid").replace(/^Value error, /, "").replace(/^String should have at least (\d+) characters?/, "must be at least $1 characters")
      .replace(/^Field required$/, "is required").replace(/^Input should be greater than (.*)$/, "must be more than $1")
      .replace(/^Input should be a valid (.*)$/, "must be a valid $1");
  }
  // A request that would take away a late fine already built up (moving a due date, a payment dated earlier) is refused
  // with LATE_FINE_CONFIRM. This shows the warning, asks Keep / Remove (Remove only for an administrator), and sends the
  // same request again with the answer. send(extra) must return VA.fetchJson(...) with `extra` merged into the body.
  // Returns the final result, or null when the person cancels.
  async function withLateFine(send, opts) {
    opts = opts || {};
    const res = await send({});
    if (res.ok || res.status !== 409 || !res.body || !res.body.error || res.body.error.code !== "LATE_FINE_CONFIRM") return res;
    const d = res.body.error.details || {};
    const amount = formatMoney(d.late_fine || 0);
    const options = [{ value: "KEEP", label: "Keep the fine (" + amount + ", added to " + (d.students > 1 ? "their" : "the") + " fines)" }];
    if (d.can_remove) options.push({ value: "REMOVE", label: "Remove the fine (kept on record)" });
    const choice = await ask({ title: "Late fine of " + amount, intro: res.body.error.message, label: "What should happen to the fine?",
      input: "select", value: "KEEP", options: options, ok: "Continue" });
    if (!choice) return null;
    const extra = { late_fine: choice };
    if (choice === "REMOVE" && opts.reasonField) {
      const why = await ask({ title: "Remove the late fine", intro: "This is kept on record with your name.", label: "Why is it removed?", ok: "Remove", danger: true });
      if (!why) return null;
      extra[opts.reasonField] = why;
    }
    return send(extra);
  }

  function normaliseError(status, body) {
    if (body && body.error && body.error.message) return body;
    if (body && Array.isArray(body.detail)) {
      const parts = body.detail.slice(0, 3).map(function (d) { return plainField(d.loc) + " " + plainMsg(d.msg); });
      return { error: { code: "VALIDATION_ERROR", message: parts.join("; ") + ".", details: body.detail }, detail: body.detail };
    }
    if (body && typeof body.detail === "string") return { error: { code: "ERROR", message: body.detail }, detail: body.detail };
    const fallback = status === 403 ? "You do not have permission to do this." : status === 404 ? "That was not found (it may have been removed)." :
      status === 409 ? "This was just submitted, so it was not saved twice. Refresh to see it." : status >= 500 ? "Something went wrong on the server. Please try again in a moment." :
      "That did not work (error " + status + ").";
    return Object.assign({}, body || {}, { error: { code: "HTTP_" + status, message: fallback } });
  }

  // A page that could not load its information says so, at the top, with a way to try again,
  // instead of showing empty tables that look like "there is nothing".
  let problemTimer = null;
  const problems = new Set();
  function loadProblem(url, body) {
    if (!document.body) return;
    problems.add(shortName(url));
    clearTimeout(problemTimer);
    problemTimer = setTimeout(function () {
      let box = document.getElementById("load-problem");
      if (!box) {
        box = document.createElement("div");
        box.id = "load-problem";
        box.className = "dash-alert error load-problem";
        box.setAttribute("role", "alert");
        const host = document.querySelector(".content-body, main, .content") || document.body;
        host.insertBefore(box, host.firstChild);
      }
      const msg = (body && body.error && body.error.message && body.error.code !== "HTTP_500") ? body.error.message : "the server did not answer properly";
      box.innerHTML = "<strong>Some of this page could not be loaded</strong> (" + escapeHtml(Array.from(problems).slice(0, 3).join(", ")) + ": " + escapeHtml(msg) +
        "). What you see may be incomplete. <button type=\"button\" class=\"role-btn small-btn\">Try again</button>";
      box.querySelector("button").addEventListener("click", function () { window.location.reload(); });
      box.hidden = false;
    }, 250);
  }

  // =========================================================================
  // Messages and downloads
  // =========================================================================
  function toast(message, tone) {
    let box = document.getElementById("toast");
    if (!box) {
      box = document.createElement("div");
      box.id = "toast";
      box.setAttribute("role", "status");
      document.body.appendChild(box);
    }
    box.className = "toast " + (tone || "info");
    box.textContent = message;
    box.hidden = false;
    clearTimeout(box._timer);
    box._timer = setTimeout(function () { box.hidden = true; }, tone === "error" ? 9000 : 4000);
  }

  // Downloads through the page (not a bare link) so that if the server cannot make the file, the person
  // reads WHY -- instead of the browser saving the error message as a file that will not open.
  async function downloadFile(url, fallbackName, label, init) {
    const reqId = netStart(url);
    try {
      const resp = await fetch(url, Object.assign({ credentials: "include" }, init || {}));
      if (!resp.ok) {
        let message = null;
        try { const j = await resp.json(); message = j && j.error && j.error.message; } catch (e) { /* not JSON */ }
        downloadFile.lastError = message || "";
        toast(message || "The " + (label || "file") + " could not be downloaded (error " + resp.status + ").", "error");
        return false;
      }
      const blob = await resp.blob();
      const m = /filename="?([^";]+)"?/i.exec(resp.headers.get("content-disposition") || "");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (m && m[1]) || fallbackName || "download";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
      const notice = resp.headers.get("X-Notice");       // e.g. ID cards printed without a batch term
      if (notice) toast(notice, "error");
      return true;
    } catch (err) {
      toast("Can't reach the server. Check your internet connection and try again.", "error");
      return false;
    } finally {
      netDone(reqId);
    }
  }

  // Any link marked  data-download="name.pdf" data-label="PDF"  downloads safely.
  document.addEventListener("click", function (e) {
    const a = e.target.closest && e.target.closest("a[data-download]");
    if (!a) return;
    e.preventDefault();
    downloadFile(a.href, a.getAttribute("data-download"), a.getAttribute("data-label"));
  });

  function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  }

  function formatDateTime(isoString) {
    try {
      const d = new Date(isoString);
      if (isNaN(d.getTime())) return isoString;
      // The same on every computer: "10 Oct, 09:30", Pakistan time.
      return d.toLocaleString("en-GB", {
        timeZone: "Asia/Karachi",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
    } catch (e) {
      return isoString;
    }
  }

  const WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const MONTH_ABBREVIATIONS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function formatDateLong(dateStr) {
    // "2026-08-21" -> "Monday, 21 Aug 2026" -- used everywhere a
    // session/schedule date is shown, across every portal. Built
    // manually rather than via toLocaleDateString: locale-based
    // formatting is inconsistent even within "day before month"
    // locales (e.g. en-GB renders September as "Sept", not "Sep"),
    // and this format needs to be exact and stable everywhere.
    if (!dateStr) return "";
    try {
      const d = new Date(dateStr.length <= 10 ? dateStr + "T00:00:00" : dateStr);
      if (isNaN(d.getTime())) return dateStr;
      return WEEKDAY_NAMES[d.getDay()] + ", " + d.getDate() + " " + MONTH_ABBREVIATIONS[d.getMonth()] + " " + d.getFullYear();
    } catch (e) {
      return dateStr;
    }
  }

  function formatTimeShort(timeStr) {
    // "13:30:00" -> "1:30 PM" (12-hour clock, as people read it). The API always returns 24-hour HH:MM[:SS].
    if (!timeStr) return "";
    const m = /^(\d{1,2}):(\d{2})/.exec(String(timeStr));
    if (!m) return String(timeStr);
    const h = parseInt(m[1], 10);
    return ((h + 11) % 12 + 1) + ":" + m[2] + " " + (h < 12 ? "AM" : "PM");
  }

  function showError(message) {
    const banner = document.getElementById("error-banner");
    if (!banner) { toast(message, "error"); return; }
    banner.setAttribute("role", "alert");
    banner.textContent = message;
    banner.hidden = false;
    // An error below the fold used to go unseen: bring it into view.
    const r = banner.getBoundingClientRect();
    if (r.top < 0 || r.bottom > window.innerHeight) banner.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function clearError() {
    const banner = document.getElementById("error-banner");
    if (!banner) return;
    banner.hidden = true;
  }

  async function tryRefreshSession() {
    return renewSession();
  }

  // "View as": while (or right after) an administrator viewed someone's screens, a page must never renew the session
  // quietly -- that would carry on with the administrator's OWN session on the person's screens (not read-only any
  // more). The view ended (30 minutes, or exited in another tab): go back to the View-as page, which says so.
  const VIEW_AS_PAGE = "/dashboard/admin/view-as";
  function viewWasOpen() {
    return document.cookie.split(/;\s*/).indexOf("vist_viewing=1") !== -1 && window.location.pathname !== VIEW_AS_PAGE;
  }
  function viewEnded() {
    try { sessionStorage.removeItem(IDENT_KEY); } catch (e) { /* ignore */ }
    clearCachedMe();
    window.location.replace(VIEW_AS_PAGE + "?ended=1");
  }

  // One renewal at a time, shared by every request that found the pass expired.
  let renewing = null;
  function renewSession() {
    if (!renewing) {
      renewing = fetch("/api/v1/auth/refresh", { method: "POST", credentials: "include" })
        .then(function (r) { return r.ok; })
        .catch(function () { return false; })
        .finally(function () { setTimeout(function () { renewing = null; }, 2000); });
    }
    return renewing;
  }

  // The session really ended (signed out elsewhere, password reset, account closed).
  // Do NOT navigate away: whatever is typed on this page stays. Sign in in another
  // tab, come back, and press Save again.
  let endedShown = false;
  function sessionEnded() {
    if (endedShown || !document.body) return;
    endedShown = true;
    const d = document.createElement("dialog");
    d.className = "modal";
    d.setAttribute("aria-labelledby", "sess-end-title");
    d.innerHTML = '<div class="modal-body"><h2 id="sess-end-title">You are signed out</h2>' +
      '<p class="cc-meta">Your session ended, so the last action was not saved. What you typed on this page is still here.</p>' +
      "<ol class=\"cc-meta\"><li>Sign in again in a new tab.</li><li>Come back to this tab and press Save again.</li></ol>" +
      '<div class="form-actions"><a class="role-btn" target="_blank" rel="noopener" href="/?reauth=1&next=close">Sign in (new tab)</a>' +
      '<button type="button" class="role-btn secondary-btn" data-done>I have signed in</button></div>' +
      '<button type="button" class="back-link modal-close-btn" data-leave>Go to the sign-in page instead</button></div>';
    document.body.appendChild(d);
    d.querySelector("[data-done]").addEventListener("click", function () { endedShown = false; d.close(); d.remove(); });
    d.querySelector("[data-leave]").addEventListener("click", function () { window.location.replace(loginRedirectPath()); });
    d.addEventListener("cancel", function (e) { e.preventDefault(); });
    d.showModal();
  }

  function allowedRoles() {
    // Each page shell declares which roles may enter via
    // <body data-allowed-roles="ADMIN,LIBRARIAN">. Defaults to ADMIN-only
    // if not specified, so every existing admin page keeps working
    // unchanged without needing this attribute added retroactively.
    const raw = document.body.getAttribute("data-allowed-roles");
    if (!raw) return ["ADMIN"];
    return raw.split(",").map(function (r) {
      return r.trim();
    });
  }

  function loginRedirectPath() {
    // There is one sign-in page for everyone. ?reauth=1 tells it not to
    // forward a "still signed in" visitor straight back to the page that
    // just rejected them.
    return "/?reauth=1&next=" + encodeURIComponent(window.location.pathname + window.location.search);
  }

  // The sign-in page stores who just signed in. Using it lets every page
  // appear at once instead of waiting on a "who am I?" round trip; the
  // session is still re-verified quietly in the background, and every API
  // call is authorised by the server regardless.
  const ME_KEY = "vist_me";
  const ME_TTL_MS = 10 * 60 * 1000;

  function readCachedMe() {
    try {
      const raw = sessionStorage.getItem(ME_KEY);
      if (!raw) return null;
      const entry = JSON.parse(raw);
      if (!entry || !entry.me || Date.now() - entry.ts > ME_TTL_MS) return null;
      if (!Array.isArray(entry.me.permissions) || !Array.isArray(entry.me.roles)) return null;
      return entry.me;
    } catch (e) {
      return null;
    }
  }
  function cacheMe(me) {
    try { sessionStorage.setItem(ME_KEY, JSON.stringify({ ts: Date.now(), me: me })); } catch (e) { /* ignore */ }
  }
  function clearCachedMe() {
    try { sessionStorage.removeItem(ME_KEY); } catch (e) { /* ignore */ }
  }

  async function fetchMeWithRefresh() {
    let me = await fetchJson("/api/v1/auth/me");
    if (!me.ok && me.status === 401) {
      if (viewWasOpen()) { viewEnded(); return me; }
      const refreshed = await tryRefreshSession();
      if (refreshed) me = await fetchJson("/api/v1/auth/me");
    }
    return me;
  }

  // Rights that open this page for someone given them on Settings -> Access control (a custom role, a right added to
  // their role, or their own right): <body data-page-rights="timetable.manage,...">. The server checks every action
  // again; this only decides whether the page is shown.
  function pageRights() {
    const raw = document.body.getAttribute("data-page-rights");
    return raw ? raw.split(",").filter(Boolean) : [];
  }
  function hasAllowedRole(roles, me) {
    const allowed = allowedRoles();
    if ((roles || []).some(function (r) { return allowed.indexOf(r) !== -1; })) return true;
    const extra = (me && me.extra_permissions) || [];
    // Help & manual stays in a trimmed administration menu (trimAdminMenu): anyone given some of its pages may read it
    if (extra.length && /^\/dashboard\/admin\/help\/?$/.test(window.location.pathname)) return true;
    return pageRights().some(function (p) { return extra.indexOf(p) !== -1; });
  }
  // Buttons marked data-need="right,..." are hidden from someone holding none of those rights (e.g. given a page as
  // View only). The server refuses the action anyway; this only spares them a button that cannot work.
  function hideWhatTheyCannotDo(me) {
    if (!me || (me.roles || []).indexOf("ADMIN") !== -1) return;
    const mine = me.permissions || [];
    document.querySelectorAll("[data-need]").forEach(function (el) {
      const need = el.getAttribute("data-need").split(",").filter(Boolean);
      if (need.length && !need.some(function (p) { return mine.indexOf(p) !== -1; })) { el.hidden = true; el.setAttribute("data-no-right", "1"); }
    });
  }
  // Someone who is not an Administrator but was given some of its pages sees only those in its menu.
  function trimAdminMenu(me) {
    if (!me || (me.roles || []).indexOf("ADMIN") !== -1 || !document.querySelector("[data-admin-menu]")) return;
    const extra = me.extra_permissions || [];
    document.querySelectorAll("[data-admin-menu] [data-nav]").forEach(function (a) {
      const rights = (a.getAttribute("data-rights") || "").split(",").filter(Boolean);
      const ok = a.getAttribute("data-nav") === "help" || rights.some(function (p) { return extra.indexOf(p) !== -1; });
      if (!ok) { a.hidden = true; a.setAttribute("data-trimmed", "1"); }
    });
    document.querySelectorAll("[data-admin-menu] .drawer-section").forEach(function (sec) {
      if (!sec.querySelector("[data-nav]:not([data-trimmed])")) sec.hidden = true;
    });
  }

  // Pages of the administration given on Settings -> Access control (a custom role, an added right, an own grant) to
  // someone whose portal is another one (a teacher, the accounts office...): listed under "Given to you" in that
  // portal's side menu, so they -- and an administrator using View as -- see them, not only in "Switch portal".
  function addGivenPages(me) {
    const nav = document.querySelector(".drawer-nav");
    const pages = (me && me.given_pages) || [];
    if (!nav || !pages.length || document.querySelector("[data-admin-menu]") || document.getElementById("nav-given")) return;
    const sec = document.createElement("div");
    sec.className = "drawer-section";
    sec.setAttribute("data-group", "Given to you");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "drawer-group";
    btn.setAttribute("aria-expanded", "true");
    btn.setAttribute("aria-controls", "nav-given");
    const name = document.createElement("span");
    name.className = "drawer-group-name";
    name.textContent = "Given to you";
    btn.appendChild(name);
    const badge = document.createElement("span");          // every section has one: wireNavMenu counts into it
    badge.className = "drawer-group-badge";
    badge.hidden = true;
    btn.appendChild(badge);
    const list = document.createElement("div");
    list.className = "drawer-group-items";
    list.id = "nav-given";
    pages.forEach(function (p) {
      const a = document.createElement("a");
      a.className = "drawer-link";
      a.href = p.href;
      a.setAttribute("data-nav", "given-" + p.href.split("/").pop());
      a.setAttribute("data-keywords", (p.group || "") + " given access");
      if (window.location.pathname === p.href) { a.classList.add("active"); a.setAttribute("aria-current", "page"); }
      const label = document.createElement("span");
      label.textContent = p.label;
      a.appendChild(label);
      list.appendChild(a);
    });
    sec.appendChild(btn);
    sec.appendChild(list);
    nav.appendChild(sec);
  }

  // Staff holding several roles (e.g. Teacher + Exam Controller) get a "Switch portal" menu in the top bar.
  // [role, name, home, short name (phones), one line on what it is for, colour]
  const PORTALS = [
    ["ADMIN", "Administration", "/dashboard/admin", "Admin", "The whole institute: settings, people, money", "#1d4ed8"],
    ["ACCOUNTS_OFFICER", "Accounts", "/dashboard/accounts", "Accounts", "Fees, payments, expenses, payroll", "#0f766e"],
    ["LIBRARIAN", "Library", "/dashboard/library", "Library", "Books, issues, returns, fines", "#9333ea"],
    ["PRINCIPAL", "Principal", "/dashboard/principal", "Principal", "Overview, attendance checks, reports", "#7c3aed"],
    ["HOD", "Department (HOD)", "/dashboard/hod", "HOD", "Your department's classes and teachers", "#0369a1"],
    ["TEACHER", "Faculty", "/dashboard/faculty", "Faculty", "Your classes, attendance, marks", "#059669"],
    ["EXAM_CONTROLLER", "Exam Department", "/dashboard/exam/home", "Exams", "Date sheets, papers, results", "#c2410c"],
    ["HOSTEL_WARDEN", "Hostel", "/dashboard/warden/home", "Hostel", "Rooms, residents, hostel attendance", "#b45309"],
    ["SECURITY_GUARD", "Gate", "/dashboard/gate/home", "Gate", "Entry and exit at the gate", "#475569"],
    ["CLINICAL_SUPERVISOR", "Clinical", "/dashboard/clinical", "Clinical", "Rotations, clinical attendance, logbooks", "#be123c"],
    ["STAFF", "Staff", "/dashboard/staff", "Staff", "Your attendance, leave, payslips", "#4338ca"],
    ["STUDENT", "Student", "/dashboard/student", "Student", "Your classes, results, fees", "#2563eb"],
  ];
  // "Switch portal" for someone with two portals or more (e.g. Teacher + Principal): a button in the top bar that says
  // which portal this is; it opens the list (under the button on wide screens, a sheet from the bottom on phones).
  function addPortalSwitcher(me) {
    const holder = document.querySelector(".content-topbar-right");
    if (!holder || !me || document.getElementById("portal-switch")) return;
    const mine = PORTALS.filter(function (p) { return (me.roles || []).indexOf(p[0]) !== -1; });
    if ((me.roles || []).indexOf("ADMIN") === -1 && (me.extra_permissions || []).length && me.admin_home) {
      mine.unshift(["", "Administration (given to you)", me.admin_home, "Admin", "The pages you were given on Access control", "#1d4ed8"]);
    }
    if (mine.length < 2) return;
    const here = window.location.pathname;
    function base(p) { return p[2].split("/").slice(0, 3).join("/"); }
    let cur = mine.find(function (p) { return p[0] && here.indexOf(base(p)) === 0; }) ||
      mine.find(function (p) { return !p[0] && here.indexOf("/dashboard/admin") === 0; }) || mine[0];
    function badge(p, cls) { return '<span class="ps-badge ' + cls + '" style="background:' + p[5] + '" aria-hidden="true">' + escapeHtml(p[1].charAt(0)) + "</span>"; }

    const wrap = document.createElement("div");
    wrap.className = "ps-wrap";
    wrap.innerHTML = '<button type="button" id="portal-switch" class="ps-btn" aria-haspopup="true" aria-expanded="false" aria-controls="ps-menu">' +
      badge(cur, "") + '<span class="ps-text"><span class="ps-cap">Portal</span><b class="ps-name">' + escapeHtml(cur[1]) + '</b><b class="ps-short">' +
      escapeHtml(cur[3]) + '</b></span><svg class="ps-chev" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>' +
      '<div class="ps-backdrop" hidden></div><div class="ps-menu" id="ps-menu" role="menu" aria-label="Switch portal" hidden><span class="ps-handle" aria-hidden="true"></span>' +
      '<span class="ps-title">Switch portal</span>' + mine.map(function (p) {
        const on = p === cur;
        return '<a role="menuitem" class="ps-item' + (on ? " on" : "") + '" href="' + escapeHtml(p[2]) + '"' + (on ? ' aria-current="page"' : "") + ">" + badge(p, "big") +
          '<span class="ps-body"><b>' + escapeHtml(p[1]) + "</b><small>" + escapeHtml(p[4]) + "</small></span>" + (on ? '<span class="ps-here">You are here</span>' : "") + "</a>";
      }).join("") + '<button type="button" class="ps-close">Close</button></div>';
    holder.insertBefore(wrap, holder.firstChild);

    const btn = wrap.querySelector(".ps-btn"), menu = wrap.querySelector(".ps-menu"), back = wrap.querySelector(".ps-backdrop");
    function open(yes) {
      menu.hidden = back.hidden = !yes;
      btn.setAttribute("aria-expanded", yes ? "true" : "false");
      if (yes) { const first = menu.querySelector(".ps-item.on") || menu.querySelector(".ps-item"); if (first) first.focus(); }
    }
    btn.addEventListener("click", function () { open(menu.hidden); });
    back.addEventListener("click", function () { open(false); });
    wrap.querySelector(".ps-close").addEventListener("click", function () { open(false); btn.focus(); });
    menu.addEventListener("keydown", function (e) {
      const items = Array.prototype.slice.call(menu.querySelectorAll(".ps-item"));
      const i = items.indexOf(document.activeElement);
      if (e.key === "Escape") { open(false); btn.focus(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    });
    document.addEventListener("click", function (e) { if (!menu.hidden && !wrap.contains(e.target)) open(false); });
  }

  // Phones (design 2B): one clean top-bar row -- title, portal, bell and a "More" button. The page's star, the Tour button,
  // the Urdu/English switch and the profile move into More's menu (CSS hides the originals on phones only); each menu item
  // simply presses the original, so everything they do stays exactly as it is.
  function addMoreMenu(me) {
    const holder = document.querySelector(".content-topbar-right");
    if (!holder || !me || document.getElementById("tb-more-btn")) return;
    const wrap = document.createElement("div");
    wrap.className = "tb-more";
    wrap.innerHTML = '<button type="button" id="tb-more-btn" class="tb-more-btn" aria-label="More" aria-haspopup="true" aria-expanded="false" aria-controls="tb-more-menu">' +
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg></button>' +
      '<div class="tb-more-menu" id="tb-more-menu" role="menu" aria-label="More" hidden></div>';
    holder.appendChild(wrap);
    const btn = wrap.querySelector("button"), menu = wrap.querySelector(".tb-more-menu");
    function item(label, act) {
      const b = document.createElement(act.href ? "a" : "button");
      if (act.href) b.href = act.href; else b.type = "button";
      b.className = "tb-more-item" + (act.danger ? " danger" : "");
      b.setAttribute("role", "menuitem");
      b.textContent = label;
      if (act.click) b.addEventListener("click", function () { open(false); act.click(); });
      menu.appendChild(b);
    }
    function build() {
      menu.innerHTML = "";
      const who = document.getElementById("whoami");
      const name = who && who.querySelector("strong"), sub = who && who.querySelector("small");
      if (name) {
        const head = document.createElement("div");
        head.className = "tb-more-who";
        head.innerHTML = "<b>" + escapeHtml(name.textContent) + "</b>" + (sub ? "<small>" + escapeHtml(sub.textContent) + "</small>" : "");
        menu.appendChild(head);
      }
      const star = document.querySelector(".content-topbar .page-star");
      if (star) item(star.getAttribute("aria-pressed") === "true" ? "\u2605 Remove from My shortcuts" : "\u2606 Add this page to My shortcuts", { click: function () { star.click(); } });
      const tour = document.getElementById("vg-tour");
      if (tour) item("Take a tour of this page", { click: function () { tour.click(); } });
      const lang = document.querySelector(".content-topbar [data-lang-toggle]");
      if (lang) item(lang.getAttribute("aria-label") || lang.textContent, { click: function () { lang.click(); } });
      const pw = document.getElementById("change-password-link");
      if (pw) item("Change password", { href: pw.getAttribute("href") });
      const out = document.getElementById("logout-btn");
      if (out) item("Logout", { danger: true, click: function () { out.click(); } });
    }
    function open(yes) {
      if (yes) build();
      menu.hidden = !yes;
      btn.setAttribute("aria-expanded", yes ? "true" : "false");
      if (yes) { const f = menu.querySelector(".tb-more-item"); if (f) f.focus(); }
    }
    btn.addEventListener("click", function () { open(menu.hidden); });
    menu.addEventListener("keydown", function (e) {
      const items = Array.prototype.slice.call(menu.querySelectorAll(".tb-more-item"));
      const i = items.indexOf(document.activeElement);
      if (e.key === "Escape") { open(false); btn.focus(); }
      else if (e.key === "ArrowDown" && items.length) { e.preventDefault(); items[(i + 1) % items.length].focus(); }
      else if (e.key === "ArrowUp" && items.length) { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    });
    document.addEventListener("click", function (e) { if (!menu.hidden && !wrap.contains(e.target)) open(false); });
  }

  // "My decisions (N)" in the top bar when something waits for this person's approval (app/approvals/inbox.py).
  const DECISION_PORTALS = ["admin", "accounts", "library", "gate", "exam", "warden", "faculty", "principal", "hod", "staff", "clinical"];
  function addDecisionsChip(me) {
    const holder = document.querySelector(".content-topbar-right");
    if (!holder || !me || me.viewing_as_by || document.getElementById("decisions-chip")) return;
    if ((me.roles || []).every(function (r) { return ["STUDENT", "PARENT", "ALUMNUS"].indexOf(r) !== -1; })) return;
    fetchJson("/api/v1/decisions/count", { quiet: true }).then(function (r) {
      if (!r.ok || !r.body || !r.body.waiting) return;
      const seg = window.location.pathname.split("/")[2] || "";
      const n = r.body.waiting;
      const a = document.createElement("a");
      a.id = "decisions-chip";
      // the same round button as the bell on phones; "My decisions" in words beside it on wide screens
      a.className = "bell-btn decisions-btn";
      a.href = DECISION_PORTALS.indexOf(seg) !== -1 ? "/dashboard/" + seg + "/decisions" : "/dashboard/decisions";
      a.setAttribute("aria-label", "My decisions: " + n + " waiting");
      a.title = "Requests waiting for your approval";
      a.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9z"/><path d="M9 13l2 2 4-4"/></svg>' +
        '<span class="decisions-label">My decisions</span><span class="bell-count">' + (n > 99 ? "99+" : n) + "</span>";
      const bell = holder.querySelector(".bell-btn, #bell-btn");
      const anchor = bell ? (bell.closest(".bell-wrap") || bell) : null;
      if (anchor && anchor.parentNode === holder) holder.insertBefore(a, anchor); else holder.insertBefore(a, holder.firstChild);
    });
  }

  // Staff who open an administration page they cannot use can ask an administrator for it (Access control -> Requests).
  // A page this person may not open (design 3B): instead of one grey line on a blank screen, a card that says whose page
  // it is and who is signed in, with the way home, signing in as someone else, and -- for staff on a page of the
  // administration -- a request to an administrator right there (Access control decides; they get a notification).
  const AREA = { admin: "the administration", accounts: "the accounts office", library: "the library", exam: "the exam department", warden: "the hostel",
    gate: "the gate", principal: "the principal", hod: "heads of department", faculty: "teachers", staff: "staff", student: "students", parent: "parents",
    clinical: "clinical supervisors", alumni: "alumni" };
  function noAccessCard(gate, me) {
    const seg = window.location.pathname.split("/")[2] || "";
    let page = (document.title || "").split(/\s[|\u2013\u2014-]\s/)[0].trim();
    if (!page || /^(home|dashboard)$/i.test(page)) page = "This page";
    const roleName = ((me.roles || []).map(function (r) { return ROLE_LABEL[r] || ""; }).filter(Boolean)[0]) || "";
    gate.className = "gate-message no-access";
    gate.innerHTML = '<div class="na-card" role="region" aria-labelledby="na-title">' +
      '<div class="na-head"><span class="na-lock" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/></svg></span>' +
      '<div><h1 id="na-title" class="na-title">' + escapeHtml(page) + (AREA[seg] ? " is for " + escapeHtml(AREA[seg]) : " isn\u2019t part of your access") + "</h1>" +
      '<p class="na-who">Signed in as <b>' + escapeHtml(me.username || "") + "</b>" + (roleName ? " (" + escapeHtml(roleName) + ")" : "") + "</p></div></div>" +
      '<div class="na-ask"></div>' +
      '<div class="na-actions"><a class="role-btn" href="/">Go to my home</a><a class="role-btn secondary-btn" href="/?reauth=1">Sign in as someone else</a></div></div>';
    offerToAsk(gate.querySelector(".na-ask"), me);
    loadIdentity(me).then(function (ident) { const b = gate.querySelector(".na-who b"); if (b && ident && ident.name) b.textContent = ident.name; }).catch(function () {});
  }

  function offerToAsk(holder, me) {
    const roles = me.roles || [];
    if (window.location.pathname.indexOf("/dashboard/admin/") !== 0 || !pageRights().length) return;
    if (!roles.length || roles.every(function (r) { return ["STUDENT", "PARENT", "ALUMNUS"].indexOf(r) !== -1; })) return;
    const box = document.createElement("div");
    box.className = "ask-access";
    box.innerHTML = '<label class="ask-label" for="ask-reason">Need this page for your work? Ask an administrator</label>' +
      '<textarea id="ask-reason" class="text-input" rows="3" maxlength="500" placeholder="What do you need it for? (the administrator sees this)"></textarea>' +
      '<div><button type="button" class="role-btn">Send request</button></div><p class="ask-msg" role="status"></p>';
    holder.appendChild(box);
    const say = box.querySelector(".ask-msg");
    box.querySelector("button").addEventListener("click", async function () {
      const reason = box.querySelector("textarea").value.trim();
      if (reason.length < 5) { say.textContent = "Say what you need it for (a few words)."; return; }
      const r = await fetchJson("/api/v1/access/ask", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page: window.location.pathname, reason: reason }) });
      say.textContent = r.ok ? r.body.message : ((r.body && r.body.error && r.body.error.message) || "Could not send.");
      say.classList.toggle("ok", !!r.ok);
      if (r.ok) { this.disabled = true; box.querySelector("textarea").disabled = true; }
    });
  }

  async function requireAdminSession() {
    const authGate = document.getElementById("auth-gate");

    // Fast path: we know who this is from the sign-in a moment ago.
    const cached = readCachedMe();
    if (cached && !cached.must_change_password && !cached.email_verification_required && hasAllowedRole(cached.roles, cached)) {
      fetchMeWithRefresh().then(function (res) {
        if (res.status === 0) return;                 // no network right now: not a reason to sign anyone out
        if (!res.ok || !res.body) {
          clearCachedMe();
          window.location.replace(loginRedirectPath());
        } else {
          cacheMe(res.body);
          // Rights changed since sign-in (Access control): draw the page again with what they hold now, so a new role
          // shows its pages and menu at once instead of after the remembered copy expires.
          const key = function (m) { return JSON.stringify([m.roles, m.permissions, m.extra_permissions, m.admin_home]); };
          if (key(res.body) !== key(cached)) window.location.reload();
        }
      });
      return cached;
    }

    const me = await fetchMeWithRefresh();
    if (me.status === 0) {
      if (authGate) {
        authGate.innerHTML = "<span>" + escapeHtml(me.body.error.message) + '</span> <button type="button" class="role-btn small-btn" id="gate-retry">Try again</button>';
        const retry = document.getElementById("gate-retry");
        if (retry) retry.addEventListener("click", function () { window.location.reload(); });
      }
      return null;
    }
    if (!me.ok || !me.body) {
      clearCachedMe();
      window.location.replace(loginRedirectPath());
      return null;
    }
    cacheMe(me.body);

    if (me.body.must_change_password || me.body.email_verification_required) {
      // Those steps come before any portal, whichever portal address was opened.
      window.location.replace(me.body.must_change_password ? "/change-password" : "/verify-email");
      return null;
    }

    if (!hasAllowedRole(me.body.roles, me.body)) {
      if (me.body.viewing_as_by) {
        // e.g. the administration in another tab, a bookmark or Back: say why, with the way out
        showViewAsBar(me.body);
        if (authGate) authGate.textContent = "You are viewing " + (me.body.username || "someone") + "'s screens (read-only). Press \u201cExit view\u201d above to use your own pages.";
        return null;
      }
      if (authGate) noAccessCard(authGate, me.body);
      return null;
    }

    return me.body;
  }

  // Wide tables turn into cards on phones: give every cell its column name
  // (CSS shows it), including rows added later by each page's own script.
  function enhanceTables() {
    document.querySelectorAll("table.dash-table").forEach(function (table) {
      if (table.dataset.enhanced) return;
      table.dataset.enhanced = "1";
      // A table fills its panel; when it is wider than the screen it scrolls inside this wrapper, not the whole page.
      const holder = table.parentElement;
      if (holder && !holder.matches(".dt-scroll, .table-scroll, .table-wrap, .sd-table-wrap, .stat-table-wrap")) {
        const wrap = document.createElement("div");
        wrap.className = "dt-scroll";
        holder.insertBefore(wrap, table);
        wrap.appendChild(table);
      }
      const heads = Array.prototype.map.call(table.querySelectorAll("thead th"), function (th) { return th.textContent.trim(); });
      if (heads.length >= 4 && !table.classList.contains("no-stack")) table.classList.add("stackable");
      const label = function (row) {
        Array.prototype.forEach.call(row.children, function (cell, i) {
          if (cell.tagName === "TD" && !cell.hasAttribute("colspan") && !cell.hasAttribute("data-label")) {
            cell.setAttribute("data-label", heads[i] || "");
          }
        });
      };
      const tbody = table.tBodies[0];
      if (!tbody) return;
      Array.prototype.forEach.call(tbody.rows, label);
      new MutationObserver(function (mutations) {
        mutations.forEach(function (m) {
          m.addedNodes.forEach(function (n) { if (n.nodeType === 1 && n.tagName === "TR") label(n); });
        });
      }).observe(tbody, { childList: true });
    });
  }

  // Pages that mark their tab bar with data-auto-tabs get tab switching for free:
  // buttons carry data-tab="x", panels carry data-tab-panel="x". #x in the URL opens that tab.
  function showTab(name) {
    const bar = document.querySelector("[data-auto-tabs]");
    if (!bar) return false;
    let found = false;
    bar.querySelectorAll("[data-tab]").forEach(function (b) {
      const on = b.getAttribute("data-tab") === name;
      found = found || on;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
      if (on && b.scrollIntoView) b.scrollIntoView({ inline: "center", block: "nearest" });
    });
    if (!found) return false;
    document.querySelectorAll("[data-tab-panel]").forEach(function (panel) {
      panel.hidden = panel.getAttribute("data-tab-panel") !== name;
    });
    return true;
  }

  function wireAutoTabs() {
    document.querySelectorAll("[data-auto-tabs]").forEach(function (bar) {
      bar.querySelectorAll("[data-tab]").forEach(function (b) {
        b.addEventListener("click", function () {
          const name = b.getAttribute("data-tab");
          showTab(name);
          try { history.replaceState(null, "", "#" + name); } catch (e) { /* ignore */ }
        });
      });
      const fromUrl = (location.hash || "").replace("#", "");
      if (fromUrl && bar.querySelector('[data-tab="' + fromUrl + '"]')) showTab(fromUrl);
      // A link to another tab of the page already open (e.g. a notification) changes only the #part: follow it.
      window.addEventListener("hashchange", function () {
        const name = (location.hash || "").replace("#", "").split("/")[0];
        const btn = name && bar.querySelector('[data-tab="' + name + '"]');
        if (btn) btn.click();
      });
    });
  }

  // Tab bars that overflow fade at the edge and keep the chosen tab in view.
  function enhanceTabs() {
    document.querySelectorAll(".portal-tabs").forEach(function (bar) {
      function update() {
        bar.classList.toggle("has-more", bar.scrollWidth - bar.clientWidth - bar.scrollLeft > 4);
        bar.classList.toggle("has-less", bar.scrollLeft > 4);
      }
      bar.addEventListener("scroll", update, { passive: true });
      window.addEventListener("resize", update);
      bar.addEventListener("click", function (e) {
        const tab = e.target.closest(".portal-tab");
        if (tab) tab.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
      });
      update();
    });
  }

  // A success or error message that appears inside a dialog must never be left
  // off-screen below a long form (on a phone that looks like "nothing happened").
  function watchDialogMessages() {
    const isMessage = function (el) {
      return el.nodeType === 1 && el.closest && el.closest("dialog") &&
        (el.classList.contains("success-text") || el.classList.contains("dash-alert") || el.classList.contains("alert"));
    };
    new MutationObserver(function (mutations) {
      mutations.forEach(function (m) {
        const el = m.target;
        if (!isMessage(el) || el.hidden || !el.textContent.trim()) return;
        // Wait a frame so the new text has been laid out.
        requestAnimationFrame(function () { el.scrollIntoView({ block: "center", behavior: "smooth" }); });
      });
    }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
  }

  // =========================================================================
  // Notification bell: unread count + a list of recent notifications on every portal.
  // =========================================================================
  const CATEGORY_LABEL = { FINANCE: "Accounts", RESULT: "Result", TASK: "Task", APPLICATION: "Application", ASSIGNMENT: "Assignment", ANNOUNCEMENT: "Announcement", LIBRARY: "Library", FINE: "Fines", COMPLAINT: "Complaints", FEE: "Fees", PAYROLL: "Payroll", GENERAL: "Update" };
  const BELL_SVG = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>';

  function timeAgo(iso) {
    const t = new Date(iso).getTime();
    if (isNaN(t)) return "";
    const sec = Math.max(0, Math.round((Date.now() - t) / 1000));
    if (sec < 60) return "just now";
    if (sec < 3600) return Math.round(sec / 60) + " min ago";
    if (sec < 86400) return Math.round(sec / 3600) + " h ago";
    if (sec < 7 * 86400) return Math.round(sec / 86400) + " d ago";
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  }

  function wireNotifications() {
    const host = document.querySelector(".content-topbar-right");
    if (!host || document.getElementById("bell-btn")) return;
    const wrap = document.createElement("div");
    wrap.className = "bell-wrap";
    wrap.innerHTML =
      '<button type="button" id="bell-btn" class="bell-btn" aria-label="Notifications" aria-haspopup="true" aria-expanded="false">' + BELL_SVG +
      '<span id="bell-count" class="bell-count" hidden></span></button>' +
      '<div id="bell-panel" class="bell-panel" role="region" aria-label="Notifications" hidden>' +
      '<div class="bell-head"><strong>Notifications</strong><button type="button" id="bell-readall" class="bell-readall">Mark all read</button></div>' +
      '<div id="bell-list" class="bell-list" aria-live="polite"></div></div>';
    host.insertBefore(wrap, host.firstChild);

    const btn = document.getElementById("bell-btn");
    const badge = document.getElementById("bell-count");
    const panel = document.getElementById("bell-panel");
    const list = document.getElementById("bell-list");
    const readAll = document.getElementById("bell-readall");
    const PAGE = 20;
    let offset = 0;
    let unread = 0;

    function setUnread(n) {
      unread = Math.max(0, n);
      badge.hidden = unread === 0;
      badge.textContent = unread > 99 ? "99+" : String(unread);
      btn.setAttribute("aria-label", unread ? "Notifications, " + unread + " unread" : "Notifications");
      readAll.hidden = unread === 0;
    }

    // The tone for a new notification (Settings -> Notifications). It plays when the unread count goes up,
    // also while the portal is in a background tab. static/js/notify-sound.js makes the sounds.
    let sound = null;
    let seen = null;
    try { const s = sessionStorage.getItem("vist_bell_seen"); if (s !== null) seen = Number(s); } catch (e) { /* private mode */ }
    function loadSound() {
      if (sound) return Promise.resolve(sound);
      return fetchJson("/api/v1/notifications/sound", { quiet: true }).then(function (r) {
        sound = r.ok && r.body ? r.body : { tone: 0, urgent_tone: 0 };
        if ((sound.tone || sound.urgent_tone) && !window.VistSound) {
          const tag = document.createElement("script");
          tag.src = "/static/js/notify-sound.js"; tag.async = true;
          document.head.appendChild(tag);
        }
        return sound;
      });
    }
    async function ring() {
      const cfg = await loadSound();
      if (!cfg.tone && !cfg.urgent_tone) return;
      const latest = await fetchJson("/api/v1/notifications/me?unread_only=true&limit=1", { quiet: true });
      const top = latest.ok && latest.body && latest.body[0];
      const urgent = !!(top && /^(URGENT|FINAL)/i.test(top.title || ""));
      const tone = urgent && cfg.urgent_tone ? cfg.urgent_tone : cfg.tone;
      if (tone && window.VistSound) window.VistSound.play(tone, { volume: cfg.volume, repeat: urgent ? Math.max(cfg.repeat || 1, 2) : cfg.repeat });
    }
    async function refreshCount() {
      const r = await fetchJson("/api/v1/notifications/me/unread-count", { quiet: true });
      if (r.ok && r.body) {
        const n = r.body.unread_count;
        if (seen !== null && n > seen) ring();
        seen = n;
        try { sessionStorage.setItem("vist_bell_seen", String(n)); } catch (e) { /* private mode */ }
        setUnread(n);
      }
    }

    function itemEl(n) {
      const a = document.createElement(n.link ? "a" : "div");
      a.className = "bell-item" + (n.is_read ? "" : " unread");
      if (n.link) a.href = n.link;
      a.innerHTML =
        '<span class="bell-cat">' + escapeHtml(CATEGORY_LABEL[n.category] || "Update") + " \u00b7 " + escapeHtml(timeAgo(n.created_at)) + "</span>" +
        '<strong class="bell-title">' + escapeHtml(n.title) + "</strong>" +
        '<span class="bell-msg">' + escapeHtml(n.message) + "</span>";
      a.addEventListener("click", function () {
        if (!n.is_read) {
          n.is_read = true;
          a.classList.remove("unread");
          setUnread(unread - 1);
          fetchJson("/api/v1/notifications/" + n.id + "/read", { method: "POST", quiet: true, keepalive: true });
        }
      });
      return a;
    }

    async function load(more) {
      if (!more) { offset = 0; list.innerHTML = '<div class="skeleton-stack"><div class="skeleton-line"></div><div class="skeleton-line short"></div><div class="skeleton-line"></div></div>'; }
      const r = await fetchJson("/api/v1/notifications/me?limit=" + PAGE + "&offset=" + offset, { quiet: true });
      const old = list.querySelector(".bell-more");
      if (old) old.remove();
      if (!more) list.innerHTML = "";
      if (!r.ok || !r.body) {
        list.innerHTML = '<p class="bell-empty">' + escapeHtml((r.body && r.body.error && r.body.error.message) || "Could not load notifications.") + "</p>";
        return;
      }
      if (!more && !r.body.length) {
        list.innerHTML = '<p class="bell-empty">You\u2019re all caught up. Nothing new.</p>';
        return;
      }
      r.body.forEach(function (n) { list.appendChild(itemEl(n)); });
      offset += r.body.length;
      if (r.body.length === PAGE) {
        const m = document.createElement("button");
        m.type = "button";
        m.className = "bell-more";
        m.textContent = "Show older";
        m.addEventListener("click", function () { m.textContent = "Loading\u2026"; load(true); });
        list.appendChild(m);
      }
    }

    function open() {
      panel.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      load(false);
    }
    function close() {
      panel.hidden = true;
      btn.setAttribute("aria-expanded", "false");
    }
    btn.addEventListener("click", function (e) { e.stopPropagation(); if (panel.hidden) open(); else close(); });
    document.addEventListener("click", function (e) { if (!panel.hidden && !wrap.contains(e.target)) close(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) { close(); btn.focus(); } });
    readAll.addEventListener("click", async function () {
      const r = await fetchJson("/api/v1/notifications/me/read-all", { method: "POST", quiet: true });
      if (r.ok) {
        setUnread(0);
        list.querySelectorAll(".bell-item.unread").forEach(function (el) { el.classList.remove("unread"); });
      }
    });

    loadSound();
    refreshCount();
    let ticks = 0;          // every 30 s while the page is in view, every 90 s in a background tab
    setInterval(function () { ticks += 1; if (!document.hidden || ticks % 3 === 0) refreshCount(); }, 30000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) refreshCount(); });
  }

  // =========================================================================
  // Who is signed in: photo (or initials), real name, roll number / role. Shown in the top bar.
  // =========================================================================
  const ROLE_LABEL = { ADMIN: "Administrator", TEACHER: "Teacher", LIBRARIAN: "Librarian", ACCOUNTS_OFFICER: "Accounts Officer", STUDENT: "Student",
    SECURITY_GUARD: "Security Guard", HOSTEL_WARDEN: "Hostel Warden", EXAM_CONTROLLER: "Exam Department", STAFF: "General Staff" };
  const IDENT_KEY = "vist_ident";

  function readCachedIdentity(me) {
    try {
      const raw = JSON.parse(sessionStorage.getItem(IDENT_KEY) || "null");
      // only this same person's name: on a shared computer the next person must never see the previous one's
      return raw && raw.uid === (me && me.id) && Date.now() - raw.ts < 30 * 60 * 1000 ? raw.ident : null;
    } catch (e) { return null; }
  }

  async function loadIdentity(me) {
    const roles = me.roles || [];
    let ident = null;
    if (roles.indexOf("STUDENT") !== -1) {
      const r = await fetchJson("/api/v1/students/me", { quiet: true });
      if (r.ok && r.body) {
        ident = { name: (r.body.first_name + " " + r.body.last_name).trim(), sub: r.body.roll_number || "Student",
                  photo: r.body.has_photo ? "/api/v1/students/me/photo" : null };
      }
    } else if (roles.length === 1 && (roles[0] === "ADMIN" || roles[0] === "PARENT")) {
      return null;       // the administrator and parents are not employee records: nothing to ask for, no noisy 404
    } else {
      const r = await fetchJson("/api/v1/employees/me", { quiet: true });
      if (r.ok && r.body) {
        ident = { name: (r.body.first_name + " " + r.body.last_name).trim(), sub: ROLE_LABEL[roles[0]] || r.body.employee_code || "Staff",
                  photo: r.body.has_photo ? "/api/v1/employees/me/photo" : null };
      }
    }
    if (ident) {
      try { sessionStorage.setItem(IDENT_KEY, JSON.stringify({ ts: Date.now(), uid: me.id, ident: ident })); } catch (e) { /* ignore */ }
    }
    return ident;
  }

  function initialsOf(name) {
    const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
  }

  function paintWhoami(me, ident) {
    const whoami = document.getElementById("whoami");
    if (!whoami) return;
    // A parent signs in with the guardian's CNIC: show "Guardian" rather than a number as their name.
    const isParent = !ident && (me.roles || []).indexOf("PARENT") !== -1 && !/[A-Za-z]/.test(me.username || "");
    const name = (ident && ident.name) || (isParent ? "Guardian" : me.username);
    const sub = (ident && ident.sub) || (isParent ? me.username : (me.roles && ROLE_LABEL[me.roles[0]]) || "");
    whoami.innerHTML =
      '<span class="whoami-avatar" aria-hidden="true">' +
      (ident && ident.photo ? '<img src="' + escapeHtml(ident.photo) + '" alt="" />' : escapeHtml(initialsOf(name))) + "</span>" +
      '<span class="whoami-text"><strong>' + escapeHtml(name) + "</strong><small>" + escapeHtml(sub + (me.must_change_password ? " \u00b7 password change required" : "")) + "</small></span>" +
      '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>';
    const img = whoami.querySelector("img");
    if (img) img.addEventListener("error", function () { img.replaceWith(document.createTextNode(initialsOf(name))); });
  }

  function showViewAsBar(me) {
    if (document.getElementById("viewas-bar")) return;
    const bar = document.createElement("div");
    bar.id = "viewas-bar";
    bar.className = "viewas-bar";
    bar.setAttribute("role", "status");
    bar.innerHTML = '<span class="viewas-eye" aria-hidden="true"></span><span class="viewas-text">Viewing as <b id="viewas-name">' + escapeHtml(me.username) +
      "</b> · read-only · opened by " + escapeHtml(me.viewing_as_by) + '</span><button type="button" class="viewas-exit">Exit view</button>';
    document.body.prepend(bar);
    document.body.classList.add("is-viewing-as");
    loadIdentity(me).then(function (ident) { if (ident && ident.name) document.getElementById("viewas-name").textContent = ident.name; }).catch(function () {});
    viewAsCountdown(bar, me.viewing_as_until);
    bar.querySelector(".viewas-exit").addEventListener("click", async function () {
      this.disabled = true;
      const r = await fetchJson("/api/v1/view-as/stop", { method: "POST" });
      try { sessionStorage.removeItem(IDENT_KEY); } catch (e) { /* ignore */ }
      location.href = (r.ok && r.body && r.body.redirect) || "/dashboard/admin";
    });
  }

  // "· 24 min left" in the bar; from 2 minutes before the end it says so plainly; at the end, back to View as.
  function viewAsCountdown(bar, until) {
    const end = until ? Date.parse(until) : NaN;
    if (!end) return;
    const text = document.createElement("span");
    text.className = "viewas-left";
    bar.querySelector(".viewas-text").appendChild(text);
    function tick() {
      const left = end - Date.now();
      if (left <= 0) { clearInterval(timer); viewEnded(); return; }
      const min = Math.ceil(left / 60000);
      bar.classList.toggle("viewas-ending", left <= 120000);
      text.textContent = left <= 120000 ? " \u00b7 ends in " + (min <= 1 ? "less than a minute" : min + " minutes") : " \u00b7 " + min + " min left";
    }
    const timer = setInterval(tick, 10000);
    tick();
  }

  // Top bars the administration shows to chosen people (Admin -> Top bars). Under the "Viewing as" bar when it is there.
  // While an administrator is viewing someone's screens, nothing is recorded for that person.
  async function showTopBars(me) {
    const r = await fetchJson("/api/v1/banners/mine", { quiet: true });
    if (!r.ok || !Array.isArray(r.body) || !r.body.length) return;
    const holder = document.createElement("div");
    holder.className = "topbars";
    holder.innerHTML = r.body.map(function (b) {
      const btn = b.button_url ? '<a class="topbar-btn" href="' + escapeHtml(b.button_url) + '"' + (b.new_tab ? ' target="_blank" rel="noopener noreferrer"' : "") +
        ' data-bar="' + escapeHtml(b.id) + '">' + escapeHtml(b.button_label || "Open") + (b.new_tab ? ' <span aria-hidden="true">\u2197</span>' : "") + "</a>" : "";
      const close = b.dismissible ? '<button type="button" class="topbar-close" data-close="' + escapeHtml(b.id) + '" aria-label="Close this notice">\u00d7</button>' : "";
      return '<div class="topbar tone-' + escapeHtml(b.tone) + '" role="region" aria-label="Notice"><span class="topbar-dot" aria-hidden="true"></span>' +
        '<span class="topbar-text">' + escapeHtml(b.message) + "</span>" + btn + close + "</div>";
    }).join("");
    const viewAs = document.getElementById("viewas-bar");
    if (viewAs) viewAs.after(holder); else document.body.prepend(holder);
    const record = function (id, what) {
      if (me.viewing_as_by) return;
      try { fetch("/api/v1/banners/" + encodeURIComponent(id) + "/" + what, { method: "POST", credentials: "same-origin", keepalive: true }); } catch (e) { /* ignore */ }
    };
    holder.addEventListener("click", function (e) {
      const a = e.target.closest("a[data-bar]"), x = e.target.closest("[data-close]");
      if (a) record(a.getAttribute("data-bar"), "click");
      if (x) { record(x.getAttribute("data-close"), "dismiss"); x.closest(".topbar").remove(); if (!holder.children.length) holder.remove(); }
    });
    // a notice that also opens as a box once after each sign-in (the owner console's payment notices); the bar stays
    const pops = r.body.filter(function (b) { return b.popup; });
    (async function popOne(i) {
      const b = pops[i];
      if (!b) return;
      const d = document.createElement("dialog");
      d.className = "modal notice-pop tone-" + b.tone;
      d.setAttribute("aria-labelledby", "notice-pop-title");
      d.innerHTML = '<div class="modal-body"><h2 id="notice-pop-title">Important notice</h2><p class="notice-pop-text">' + escapeHtml(b.message) + "</p>" +
        '<div class="form-actions">' + (b.button_url ? '<a class="role-btn secondary-btn" href="' + escapeHtml(b.button_url) + '"' + (b.new_tab ? ' target="_blank" rel="noopener noreferrer"' : "") +
        ">" + escapeHtml(b.button_label || "Open") + "</a>" : "") + '<button type="button" class="role-btn" data-pop-ok>OK, I understand</button></div></div>';
      document.body.appendChild(d);
      const done = function () {
        if (d.open) d.close(); d.remove();
        if (!me.viewing_as_by) { try { fetch("/api/v1/banners/" + encodeURIComponent(b.id) + "/popup-closed", { method: "POST", credentials: "same-origin", keepalive: true }); } catch (e) { /* ignore */ } }
        popOne(i + 1);
      };
      d.querySelector("[data-pop-ok]").addEventListener("click", done);
      d.addEventListener("cancel", function (e) { e.preventDefault(); done(); });
      d.showModal();
      d.querySelector("[data-pop-ok]").focus();
    })(0);
  }

  // The institute's licence (owner console, app/licence): modules switched off by the plan leave the menus, and a bar says
  // when the subscription is about to end (administrators) or the portal is read-only (everyone).
  async function licenceNotice(me) {
    const r = await fetchJson("/api/v1/licence/me", { quiet: true });
    if (!r.ok || !r.body || (!r.body.set && !r.body.billing)) return;
    const L = r.body, offPages = L.off_pages || [], offPortals = L.off_portals || [];
    if (offPages.length || offPortals.length) {
      document.querySelectorAll("a[href^='/dashboard/']").forEach(function (a) {
        const p = (a.getAttribute("href") || "").split("?")[0].split("#")[0].split("/");      // ["", "dashboard", portal, page]
        if (offPortals.indexOf(p[2]) !== -1 || (p[3] && offPages.indexOf(p[3]) !== -1)) {
          a.hidden = true; a.setAttribute("data-not-in-plan", "1");
          const li = a.closest("li"); if (li && !li.querySelector("a:not([data-not-in-plan])")) li.hidden = true;
        }
      });
    }
    const admin = (me.roles || []).indexOf("ADMIN") !== -1;
    let text = "", tone = "yellow";
    const when = function (d) { try { return new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }); } catch (e) { return d; } };
    const contact = L.contact ? " " + L.contact : "";
    if (L.state === "READ_ONLY") {
      tone = "red";
      text = "The portal is read-only for now" + (L.reason ? ": " + L.reason.replace(/\.$/, "") : "") + ". You can still see and download everything, but nothing can be changed." + contact;
    } else if (admin && L.state === "GRACE") {
      text = "The subscription has ended. The portal becomes read-only on " + when(L.read_only_from) + " (in " + L.days_left + " day" + (L.days_left === 1 ? "" : "s") + ") unless it is renewed." + contact;
    } else if (admin && L.state === "EXPIRING") {
      text = "The subscription ends on " + when(L.expires_on) + (L.days_left === 0 ? " (today)" : " (in " + L.days_left + " day" + (L.days_left === 1 ? "" : "s") + ")") + ". Renew it to keep everything working." + contact;
    }
    // the owner's open invoices (administrators only): each one opens as a page to print or save as PDF
    let bills = "";
    if (admin && L.billing && (L.billing.invoices || []).length) {
      const cur = L.billing.currency || "Rs";
      const amt = function (v) { return cur + " " + Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 2 }); };
      const late = L.billing.invoices.some(function (i) { return i.overdue; });
      bills = '<div class="topbar tone-' + (late ? "red" : "yellow") + '" role="status"><span class="topbar-dot" aria-hidden="true"></span><span class="topbar-text">' +
        L.billing.invoices.map(function (i) {
          return (i.overdue ? "Overdue: " : "") + "invoice " + escapeHtml(i.number) + " for " + escapeHtml(amt(i.left)) + (i.overdue ? " was due on " : " is due on ") +
            escapeHtml(when(i.due_on)) + ' <a href="/api/v1/licence/invoices/' + encodeURIComponent(i.id) + '" target="_blank" rel="noopener">View invoice</a>';
        }).join(" · ") + (L.billing.contact ? " " + escapeHtml(L.billing.contact) : "") + "</span></div>";
    }
    if (!text && !bills) return;
    const bar = document.createElement("div");
    bar.className = "topbars licence-bar";
    bar.innerHTML = (text ? '<div class="topbar tone-' + tone + '" role="status"><span class="topbar-dot" aria-hidden="true"></span><span class="topbar-text">' + escapeHtml(text) + "</span></div>" : "") + bills;
    const viewAs = document.getElementById("viewas-bar");
    if (viewAs) viewAs.after(bar); else document.body.prepend(bar);
  }

  // The number of announcements I have not opened yet, shown beside "Announcements" in the menu.
  function wireAnnouncementBadge(me) {
    if ((me.roles || []).indexOf("ADMIN") !== -1 && (me.roles || []).length === 1) return;
    const paint = function (n) {
      // Only the menu links (side menu, phone bar), not "View all" links inside pages.
      document.querySelectorAll('.drawer a[href$="/announcements"], .bottom-nav a[href$="/announcements"], .bottom-sheet a[href$="/announcements"]').forEach(function (link) {
        const old = link.querySelector(".nav-badge");
        if (old) old.remove();
        if (n > 0) {
          const b = document.createElement("span");
          b.className = "nav-badge";
          b.textContent = n > 99 ? "99+" : String(n);
          b.setAttribute("aria-label", n + " unread");
          link.appendChild(b);
        }
      });
    };
    window.addEventListener("announcements:unread", function (e) { paint(e.detail); });
    fetchJson("/api/v1/announcements/unread-count", { quiet: true }).then(function (r) { if (r.ok && r.body) paint(r.body.unread_count); });
  }

  // Applications: for the administration, how many are waiting; for everyone else, how many are waiting for MY answer.
  function wireApplicationBadge() {
    const paint = function (n) {
      document.querySelectorAll('a[href$="/applications"]').forEach(function (link) {
        const old = link.querySelector(".nav-badge");
        if (old) old.remove();
        if (n > 0) {
          const b = document.createElement("span");
          b.className = "nav-badge";
          b.textContent = n > 99 ? "99+" : String(n);
          b.setAttribute("aria-label", n + " need attention");
          link.appendChild(b);
        }
      });
    };
    window.addEventListener("applications:badge", function (e) { paint(e.detail); });
    fetchJson("/api/v1/applications/badge", { quiet: true }).then(function (r) { if (r.ok && r.body) paint(r.body.count); });
  }

  // Tasks: how many are waiting for MY answer (and, for the administration, how many flags need a decision).
  function wireTaskBadge(me) {
    const roles = me.roles || [];
    // Students and parents have no tasks: do not ask (it would only be refused).
    if (roles.every(function (r) { return r === "STUDENT" || r === "PARENT"; })) return;
    const paint = function (n) {
      document.querySelectorAll('a[href$="/tasks"]').forEach(function (link) {
        const old = link.querySelector(".nav-badge");
        if (old) old.remove();
        if (n > 0) {
          const b = document.createElement("span");
          b.className = "nav-badge";
          b.textContent = n > 99 ? "99+" : String(n);
          b.setAttribute("aria-label", n + " need attention");
          link.appendChild(b);
        }
      });
    };
    window.addEventListener("tasks:badge", function (e) { paint(e.detail); });
    fetchJson("/api/v1/tasks/summary", { quiet: true }).then(function (r) { if (r.ok && r.body) paint(r.body.badge); });
  }

  function wireDrawer() {
    const drawer = document.getElementById("drawer");
    const backdrop = document.getElementById("drawer-backdrop");
    const openBtn = document.getElementById("drawer-open");
    const closeBtn = document.getElementById("drawer-close");
    const moreBtn = document.getElementById("bottom-more");
    if (!drawer || !backdrop || !openBtn || !closeBtn) return;

    let opener = null;
    function openDrawer(e) {
      opener = (e && e.currentTarget) || openBtn;
      drawer.classList.add("drawer-open");
      backdrop.hidden = false;
      openBtn.setAttribute("aria-expanded", "true");
      const first = drawer.querySelector("a.drawer-link, button");
      if (first) first.focus();
    }
    function closeDrawer() {
      if (!drawer.classList.contains("drawer-open")) return;
      drawer.classList.remove("drawer-open");
      backdrop.hidden = true;
      openBtn.setAttribute("aria-expanded", "false");
      if (opener && window.innerWidth < 900) opener.focus();
    }
    // Keep the keyboard inside the open menu on small screens.
    drawer.addEventListener("keydown", function (e) {
      if (e.key !== "Tab" || !drawer.classList.contains("drawer-open") || window.innerWidth >= 900) return;
      const items = Array.prototype.filter.call(drawer.querySelectorAll("a[href], button:not([disabled])"), function (x) { return x.offsetParent !== null; });
      if (!items.length) return;
      const firstEl = items[0], lastEl = items[items.length - 1];
      if (e.shiftKey && document.activeElement === firstEl) { e.preventDefault(); lastEl.focus(); }
      else if (!e.shiftKey && document.activeElement === lastEl) { e.preventDefault(); firstEl.focus(); }
    });

    openBtn.addEventListener("click", openDrawer);
    if (moreBtn) moreBtn.addEventListener("click", openDrawer);
    // Choosing a page from the menu should never leave the menu covering it.
    drawer.addEventListener("click", function (e) { if (e.target.closest("a.drawer-link") && window.innerWidth < 900) closeDrawer(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeDrawer(); });
    closeBtn.addEventListener("click", closeDrawer);
    backdrop.addEventListener("click", closeDrawer);
  }

  // ------------------------------------------------------------------ the menu: open / closed groups, search, badges
  // Each group heading opens and closes; the group of the open page is always open, the others stay as this person
  // left them (remembered per portal in this browser). The search box filters every page, including setup pages kept
  // off the list (Settings -> More tools); Enter opens the first match, "/" or Ctrl+K jumps to it.
  function wireNavMenu() {
    const nav = document.querySelector(".drawer .drawer-nav");
    if (!nav) return;
    const portal = (location.pathname.split("/")[2] || "home");
    const KEY = "vist_nav_groups:" + portal;
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (e) { saved = {}; }
    const sections = Array.prototype.slice.call(nav.querySelectorAll(".drawer-section"));
    function setOpen(sec, open) {
      const btn = sec.querySelector(".drawer-group"), list = sec.querySelector(".drawer-group-items");
      if (!btn || !list) return;
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      list.hidden = !open;
      groupBadges();
    }
    function applySaved() {
      sections.forEach(function (sec) {
        const name = sec.getAttribute("data-group");
        setOpen(sec, sec.classList.contains("has-active") || saved[name] === true);
      });
    }
    sections.forEach(function (sec) {
      const head = sec.querySelector(".drawer-group");
      if (!head) return;
      head.addEventListener("click", function () {
        if (nav.classList.contains("searching")) return;
        const open = this.getAttribute("aria-expanded") !== "true";
        setOpen(sec, open);
        saved[sec.getAttribute("data-group")] = open;
        try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (e) { /* private mode: not remembered */ }
      });
    });
    // A closed group shows the total of the waiting-work badges inside it.
    function groupBadges() {
      sections.forEach(function (sec) {
        const b = sec.querySelector(".drawer-group-badge");
        if (!b || !sec.querySelector(".drawer-group")) return;     // a section without a badge: nothing to count into
        let n = 0;
        sec.querySelectorAll(".drawer-group-items .nav-badge").forEach(function (x) { n += parseInt(x.textContent, 10) || 0; });
        const closed = sec.querySelector(".drawer-group").getAttribute("aria-expanded") !== "true";
        const text = n > 99 ? "99+" : String(n);
        if (b.hidden !== !(closed && n > 0)) b.hidden = !(closed && n > 0);
        if (b.textContent !== text) { b.textContent = text; b.setAttribute("aria-label", n + " waiting"); }
      });
    }
    // only the links' own badges are watched (not the group badges this writes), so it cannot loop
    const watch = new MutationObserver(groupBadges);
    sections.forEach(function (sec) { const items = sec.querySelector(".drawer-group-items"); if (items) watch.observe(items, { childList: true, subtree: true, characterData: true }); });

    const input = document.getElementById("nav-search");
    const none = document.getElementById("nav-noresult");
    const links = Array.prototype.slice.call(nav.querySelectorAll("a.drawer-link[data-nav]"));
    const norm = function (t) { return String(t || "").toLowerCase().replace(/[^a-z0-9\u0600-\u06ff]+/g, " ").trim(); };
    links.forEach(function (a) {
      const sec = a.closest(".drawer-section");
      a._words = norm((a.textContent || "") + " " + (a.getAttribute("data-keywords") || "") + " " + (sec ? sec.getAttribute("data-group") : ""));
      a._name = norm(a.textContent);
    });
    function filter() {
      const q = norm(input.value);
      if (!q) {
        nav.classList.remove("searching");
        links.forEach(function (a) { a.hidden = a.classList.contains("drawer-hub") && !a.classList.contains("active"); a.classList.remove("nav-first"); });
        sections.forEach(function (sec) { sec.hidden = false; });
        none.hidden = true;
        applySaved();
        return;
      }
      nav.classList.add("searching");
      const words = q.split(" ");
      let first = null, count = 0;
      // pages whose name starts with what was typed come first for Enter
      links.forEach(function (a) {
        const hit = words.every(function (w) { return a._words.indexOf(w) !== -1; });
        a.hidden = !hit;
        a.classList.remove("nav-first");
        if (hit) { count += 1; if (!first || (a._name.indexOf(q) === 0 && first._name.indexOf(q) !== 0)) first = a; }
      });
      if (first) first.classList.add("nav-first");
      sections.forEach(function (sec) {
        const any = sec.querySelector("a.drawer-link:not([hidden])");
        sec.hidden = !any;
        sec.querySelector(".drawer-group").setAttribute("aria-expanded", "true");
        sec.querySelector(".drawer-group-items").hidden = false;
      });
      none.hidden = count > 0;
    }
    if (input) {
      input.addEventListener("input", filter);
      input.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          const a = nav.querySelector("a.nav-first") || nav.querySelector("a.drawer-link[data-nav]:not([hidden])");
          if (a && input.value.trim()) { e.preventDefault(); window.location.href = a.href; }
        } else if (e.key === "Escape" && input.value) {
          e.stopPropagation(); input.value = ""; filter();
        } else if (e.key === "ArrowDown") {
          const a = nav.querySelector("a.drawer-link[data-nav]:not([hidden])");
          if (a) { e.preventDefault(); a.focus(); }
        }
      });
      document.addEventListener("keydown", function (e) {
        const t = e.target, typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
        const slash = e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey;
        const ctrlK = (e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K");
        if (!slash && !ctrlK) return;
        if (document.querySelector("dialog[open]")) return;
        e.preventDefault();
        const drawer = document.getElementById("drawer"), openBtn = document.getElementById("drawer-open");
        if (drawer && !drawer.classList.contains("drawer-open") && window.innerWidth < 900 && openBtn) openBtn.click();
        input.focus(); input.select();
      });
    }
    applySaved();
    wireShortcuts(nav, portal, links);
    wireNavBadges();
  }

  // My shortcuts: a star beside the page title adds the page to a "My shortcuts" group at the top of the menu.
  // Kept per person and per portal on the server (GET/PUT /api/v1/nav/shortcuts), so it follows them to any device.
  function wireShortcuts(nav, portal, links) {
    const byslug = {};
    links.forEach(function (a) { byslug[a.getAttribute("data-nav")] = a; });
    const sec = document.createElement("div");
    sec.className = "drawer-shortcuts";
    sec.hidden = true;
    sec.innerHTML = '<div class="drawer-shortcuts-h">My shortcuts</div><div class="drawer-group-items"></div>';
    const anchor = document.getElementById("nav-noresult");
    if (anchor) anchor.insertAdjacentElement("afterend", sec); else nav.insertBefore(sec, nav.firstChild);
    const list = sec.querySelector(".drawer-group-items");
    let slugs = [];
    let max = 12;
    function render() {
      list.innerHTML = "";
      slugs.forEach(function (slug) {
        const a = byslug[slug];
        if (!a) return;                                   // a page this person can no longer see: skipped
        const c = a.cloneNode(true);
        c.hidden = false;
        c.removeAttribute("aria-current");
        c.classList.add("drawer-shortcut");
        list.appendChild(c);
      });
      sec.hidden = !list.children.length;
      paintStar();
    }
    const active = nav.querySelector("a.drawer-link.active[data-nav]");
    const title = document.querySelector(".content-title");
    let star = null;
    if (active && title) {
      star = document.createElement("button");
      star.type = "button";
      star.className = "page-star";
      title.appendChild(star);
      star.addEventListener("click", async function () {
        const slug = active.getAttribute("data-nav");
        const on = slugs.indexOf(slug) !== -1;
        if (!on && slugs.length >= max) { toast("You can keep " + max + " shortcuts. Remove one first.", "error"); return; }
        const next = on ? slugs.filter(function (x) { return x !== slug; }) : slugs.concat([slug]);
        star.disabled = true;
        const r = await fetchJson("/api/v1/nav/shortcuts", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ portal: portal, slugs: next }) });
        star.disabled = false;
        if (!r.ok) { toast("Could not save your shortcut.", "error"); return; }
        slugs = r.body.slugs;
        render();
        toast(on ? "Removed from My shortcuts." : "Added to My shortcuts (top of the menu).");
      });
    }
    function paintStar() {
      if (!star) return;
      const on = slugs.indexOf(active.getAttribute("data-nav")) !== -1;
      star.textContent = on ? "\u2605" : "\u2606";
      star.setAttribute("aria-pressed", on ? "true" : "false");
      star.setAttribute("aria-label", on ? "Remove this page from My shortcuts" : "Add this page to My shortcuts");
      star.title = star.getAttribute("aria-label");
    }
    paintStar();
    fetchJson("/api/v1/nav/shortcuts?portal=" + encodeURIComponent(portal), { quiet: true }).then(function (r) {
      if (!r.ok || !r.body) return;
      slugs = r.body.slugs || [];
      max = r.body.max || max;
      render();
    });
  }

  // Waiting work beside menu links: approvals, profile changes, certificate requests, result sheets.
  // Each count is only sent to people who can act on it (GET /api/v1/nav/badges).
  function wireNavBadges() {
    if (!document.querySelector("[data-badge]")) return;
    const paint = function (counts) {
      document.querySelectorAll("[data-badge]").forEach(function (link) {
        const n = counts[link.getAttribute("data-badge")] || 0;
        let b = link.querySelector(".nav-badge");
        if (!n) { if (b) b.remove(); return; }
        if (!b) { b = document.createElement("span"); b.className = "nav-badge"; link.appendChild(b); }
        b.textContent = n > 99 ? "99+" : String(n);
        b.setAttribute("aria-label", n + " waiting");
      });
    };
    const load = function () {
      fetchJson("/api/v1/nav/badges", { quiet: true }).then(function (r) { if (r.ok && r.body) paint(r.body); });
    };
    load();
    setInterval(function () { if (document.visibilityState === "visible") load(); }, 180000);
  }

  function wireLogout() {
    const logoutBtn = document.getElementById("logout-btn");
    if (!logoutBtn) return;
    logoutBtn.addEventListener("click", async function () {
      logoutBtn.disabled = true;
      clearCachedMe();
      try { sessionStorage.removeItem(IDENT_KEY); } catch (e) { /* ignore */ }
      try {
        await fetch("/api/v1/auth/logout", { method: "POST", credentials: "include" });
      } catch (e) {
        // Cookie is short-lived regardless — proceed to the landing page
        // even if the network call itself failed.
      }
      window.location.replace("/");
    });
  }

  // "My email" in the menu, under "Change password": verify or change the address notices are emailed to.
  function wireEmailLink() {
    const pw = document.getElementById("change-password-link");
    if (!pw || document.getElementById("my-email-link")) return;
    const a = document.createElement("a");
    a.id = "my-email-link"; a.className = "drawer-link"; a.href = "/verify-email?from=menu";
    a.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg><span>My email</span>';
    pw.parentNode.insertBefore(a, pw.nextSibling);
  }

  // ------------------------------------------------------------------ the portal as an app
  // The service worker (/sw.js) shows push notifications; "Install app" and "Phone notifications" sit in the menu
  // under "My email". Push itself is sent by the server (app/push) once the person turns it on for a device.
  let installPrompt = null;
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault(); installPrompt = e;
    const link = document.getElementById("install-app-link"); if (link) link.hidden = false;
  });
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").then(refreshPushKey).catch(function () { /* push just stays off */ });
    });
  }
  // When the server's push keys are changed (a new VAPID key pair), phones that had notifications on quietly move to the
  // new key the next time the portal is opened, so nobody has to turn notifications on again.
  async function refreshPushKey(reg) {
    try {
      if (!reg || !reg.pushManager || !("Notification" in window) || Notification.permission !== "granted") return;
      const sub = await reg.pushManager.getSubscription();
      if (!sub || !sub.options || !sub.options.applicationServerKey) return;
      const r = await fetchJson("/api/v1/push/key", { quiet: true });
      if (!r.ok || !r.body || !r.body.enabled || !r.body.public_key) return;
      const now = keyBytes(r.body.public_key), had = new Uint8Array(sub.options.applicationServerKey);
      if (had.length === now.length && had.every(function (v, i) { return v === now[i]; })) return;
      const oldEndpoint = sub.endpoint;
      await sub.unsubscribe().catch(function () {});
      const fresh = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: now });
      await fetchJson("/api/v1/push/subscribe", { method: "POST", quiet: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(fresh.toJSON()) });
      await fetchJson("/api/v1/push/unsubscribe", { method: "POST", quiet: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint: oldEndpoint }) });
    } catch (e) { /* the person can turn it on again from the menu */ }
  }
  const isStandalone = function () { return window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true; };
  const isIos = function () { return /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1); };
  function keyBytes(b64) {
    const pad = "=".repeat((4 - (b64.length % 4)) % 4), raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function menuLink(id, label, icon) {
    const a = document.createElement("a");
    a.id = id; a.className = "drawer-link"; a.href = "#";
    a.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + icon + "</svg><span>" + label + "</span>";
    return a;
  }
  function wireAppLinks(me) {
    const after = document.getElementById("my-email-link") || document.getElementById("change-password-link");
    if (!after || document.getElementById("push-link")) return;
    const install = menuLink("install-app-link", "Install app", '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M12 7v7M9 11l3 3 3-3"/>');
    install.hidden = !(installPrompt || (isIos() && !isStandalone()));
    install.addEventListener("click", async function (e) {
      e.preventDefault();
      if (installPrompt) { installPrompt.prompt(); const r = await installPrompt.userChoice; if (r && r.outcome === "accepted") install.hidden = true; installPrompt = null; return; }
      appDialog("Install the app", "<p>On iPhone or iPad, in Safari: tap the <b>Share</b> button, then <b>Add to Home Screen</b>, then <b>Add</b>.</p>" +
        "<p>Open the portal from its new Home Screen icon, then turn on <b>Phone notifications</b> in the menu.</p>");
    });
    const bell = menuLink("push-link", "Phone notifications", '<path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10 21h4"/>');
    bell.addEventListener("click", function (e) { e.preventDefault(); pushDialog(me); });
    after.parentNode.insertBefore(bell, after.nextSibling);
    after.parentNode.insertBefore(install, after.nextSibling);
  }
  function appDialog(title, html, buttons) {
    const old = document.getElementById("app-dialog"); if (old) old.remove();
    const d = document.createElement("dialog");
    d.id = "app-dialog"; d.className = "modal"; d.setAttribute("aria-labelledby", "app-dialog-title");
    d.innerHTML = '<div class="modal-body"><h2 id="app-dialog-title">' + escapeHtml(title) + '</h2><div class="app-dialog-text">' + html + "</div>" +
      '<p class="dash-alert error" id="app-dialog-error" hidden></p><div class="form-actions app-dialog-actions"></div>' +
      '<button type="button" class="modal-close-btn" data-close>Close</button></div>';
    (buttons || []).forEach(function (b) {
      const el = document.createElement("button"); el.type = "button"; el.className = "role-btn" + (b.secondary ? " secondary-btn" : "");
      el.textContent = b.label; el.addEventListener("click", function () { b.run(el, d); }); d.querySelector(".app-dialog-actions").appendChild(el);
    });
    d.querySelector("[data-close]").addEventListener("click", function () { d.close(); d.remove(); });
    document.body.appendChild(d); d.showModal();
    return d;
  }
  async function pushDialog(me) {
    const r = await fetchJson("/api/v1/push/key", { quiet: true });
    if (!r.ok || !r.body.enabled) return appDialog("Phone notifications", "<p>Push notifications are not set up on this server yet. Ask the administration.</p>");
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      return appDialog("Phone notifications", isIos() && !isStandalone()
        ? "<p>On iPhone and iPad, notifications work in the installed app: in Safari tap <b>Share</b> \u2192 <b>Add to Home Screen</b>, open the portal from that icon, then come back here.</p>"
        : "<p>This browser cannot receive push notifications. Try Chrome, Edge, Firefox or Samsung Internet, or the installed app.</p>");
    }
    const reg = await navigator.serviceWorker.register("/sw.js");
    await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    const fail = function (d, text) { const e = d.querySelector("#app-dialog-error"); e.textContent = text; e.hidden = false; };
    const blocked = window.Notification && Notification.permission === "denied";
    const status = sub ? "<p><b>On</b> for this device. Messages from the portal (applications, fees, results, notices\u2026) appear on this device even when the portal is closed.</p>"
      : blocked ? "<p>Notifications are <b>blocked</b> for this site in the browser settings. Allow them there (site settings \u2192 Notifications), then try again.</p>"
      : "<p><b>Off</b> for this device. Turn it on to get messages from the portal on this phone or computer, even when the portal is closed.</p>";
    const devices = "<p class=\"cc-meta\">Turned on for " + r.body.devices + " device" + (r.body.devices === 1 ? "" : "s") + " of yours.</p>";
    const buttons = sub ? [
      { label: "Send a test", run: async function (b, d) { b.disabled = true; const t = await fetchJson("/api/v1/push/test", { method: "POST" }); b.disabled = false;
        if (!t.ok || !t.body.sent) fail(d, "The test could not be delivered. Turn it off and on again."); else toast("Test sent. It should appear in a few seconds."); } },
      { label: "Turn off", secondary: true, run: async function (b, d) {
        b.disabled = true; const endpoint = sub.endpoint; await sub.unsubscribe().catch(function () {});
        await fetchJson("/api/v1/push/unsubscribe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint: endpoint }) });
        d.close(); d.remove(); toast("Phone notifications are off for this device."); } },
    ] : blocked ? [] : [
      { label: "Turn on", run: async function (b, d) {
        if (me.viewing_as_by) return fail(d, "Not while viewing someone else's screens.");
        b.disabled = true;
        try {
          const perm = await Notification.requestPermission();
          if (perm !== "granted") { b.disabled = false; return fail(d, "Notifications were not allowed. Allow them for this site, then try again."); }
          sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(r.body.public_key) });
          const s = await fetchJson("/api/v1/push/subscribe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(sub.toJSON()) });
          if (!s.ok) { b.disabled = false; return fail(d, (s.body && s.body.error && s.body.error.message) || "Could not turn it on."); }
          await fetchJson("/api/v1/push/test", { method: "POST" });
          d.close(); d.remove(); toast("Phone notifications are on. A test message is on its way.");
        } catch (err) { b.disabled = false; fail(d, "This browser refused: " + (err && err.message ? err.message : "unknown reason")); }
      } },
    ];
    appDialog("Phone notifications", status + devices, buttons);
  }

  async function initShell() {
    const me = await requireAdminSession();
    if (!me) return null; // requireAdminSession already redirected or showed a message

    if (me.must_change_password) {
      // Real enforcement now exists server-side — every other endpoint
      // this shell's pages would call next (dashboard stats, lists,
      // anything) will 403 immediately for an account in this state.
      // Redirect here too, not just at login, so bookmarking or
      // reloading a dashboard URL directly can't leave someone looking
      // at a broken page full of failed requests.
      window.location.replace("/change-password");
      return null;
    }
    if (me.email_verification_required) {
      // The administration requires a verified email first: the API refuses everything else until then.
      window.location.replace("/verify-email");
      return null;
    }

    const authGate = document.getElementById("auth-gate");
    const shell = document.getElementById("app-shell");

    if (authGate) authGate.hidden = true;
    if (shell) shell.hidden = false;

    paintWhoami(me, readCachedIdentity(me));
    loadIdentity(me).then(function (ident) { if (ident) paintWhoami(me, ident); });

    addGivenPages(me);
    wireDrawer();
    wireNavMenu();
    wireEmailLink();
    wireAppLinks(me);
    wireLogout();
    wireNotifications();
    wireAnnouncementBadge(me);
    wireApplicationBadge();
    wireTaskBadge(me);
    wireAutoTabs();
    enhanceTables();
    // Tables drawn later by a page's script (inside cards and dialogs) get the same treatment.
    let tablesQueued = false;
    new MutationObserver(function () {
      if (tablesQueued) return;
      tablesQueued = true;
      requestAnimationFrame(function () { tablesQueued = false; enhanceTables(); });
    }).observe(document.body, { childList: true, subtree: true });
    enhanceTabs();
    watchDialogMessages();

    // An admin visiting the Library / Accounts portals gets a way back.
    const backToAdmin = document.getElementById("back-to-admin");
    if (backToAdmin && (me.roles || []).indexOf("ADMIN") !== -1) backToAdmin.hidden = false;

    // An administrator looking at this person's screens ("view as"): say so on every page, read-only, with a way out.
    if (me.viewing_as_by) showViewAsBar(me);
    showTopBars(me);
    licenceNotice(me);

    insertSkeletons(document.querySelector(".content-main") || document);
    trimAdminMenu(me);
    hideWhatTheyCannotDo(me);
    addPortalSwitcher(me);
    addMoreMenu(me);
    addDecisionsChip(me);
    payClearanceDialog(me);
    document.dispatchEvent(new CustomEvent("vistadmin:ready", { detail: { me: me } }));
    // Tours, "what to do now" and the administrator's setup checklist on every page (static/js/guide.js)
    if (document.querySelector(".content-main") && !document.getElementById("vist-guide-js")) {
      const g = document.createElement("script");
      g.id = "vist-guide-js";
      g.src = "/static/js/guide.js";
      g.onload = function () { if (window.VistGuide) window.VistGuide.start(me); };
      document.head.appendChild(g);
    }
    return me;
  }

  // Pay clearance (Settings -> Pay clearance): once a day after signing in, someone with duties still open is told their salary
  // can be held until they finish them -- or that a past month's salary is held. Nothing is shown while the feature is off.
  async function payClearanceDialog(me) {
    if (!me || me.viewing_as_by) return;
    const roles = me.roles || [];
    if (!roles.length || roles.every(function (r) { return r === "STUDENT" || r === "PARENT" || r === "ALUMNI"; })) return;
    const day = new Date().toISOString().slice(0, 10);
    const key = "vist.payclear:" + me.id + ":" + day;
    try { if (localStorage.getItem(key)) return; } catch (e) { /* ignore */ }
    const r = await fetchJson("/api/v1/payroll/clearance/me", { quiet: true });
    if (!r.ok || !r.body || !r.body.on || !r.body.show) return;
    const portal = (location.pathname.split("/")[2] || "admin");
    const LINKS = { TASKS: "/dashboard/" + portal + "/tasks", ATTENDANCE: "/dashboard/faculty/attendance",
                    TOPICS: "/dashboard/faculty/courses", RESULTS: "/dashboard/faculty/grading" };
    function list(items) {
      return '<ul class="payclear-list">' + items.map(function (i) {
        const more = (i.list || []).slice(0, 4).map(function (x) { return "<li>" + escapeHtml(x) + "</li>"; }).join("") +
          ((i.list || []).length > 4 ? "<li>\u2026 and " + ((i.list || []).length - 4) + " more</li>" : "");
        return '<li><strong>' + escapeHtml(i.label) + '</strong> <a class="link-btn" href="' + LINKS[i.key] + '">Open</a>' +
          (more ? '<ul class="payclear-sub">' + more + "</ul>" : "") + "</li>";
      }).join("") + "</ul>";
    }
    let html = "";
    (r.body.held || []).forEach(function (h) {
      html += h.now_clear
        ? '<p class="payclear-ok">Your salary for <strong>' + escapeHtml(h.month_label) + "</strong> was held. You have now finished everything for that month, so the accounts office can pay it.</p>"
        : '<p class="payclear-held">Your salary for <strong>' + escapeHtml(h.month_label) + "</strong> is <strong>held</strong> until you complete:</p>" + list(h.items || []);
    });
    const prev = r.body.previous;
    if (prev && prev.items && prev.items.length) {
      html += '<p class="payclear-held">Your salary for <strong>' + escapeHtml(prev.month_label) + "</strong> will be <strong>held</strong> when the payroll is made, unless you complete:</p>" + list(prev.items);
    }
    const cur = r.body.current;
    if (cur && cur.items && cur.items.length && !cur.excused) {
      html += "<p>Your salary for <strong>" + escapeHtml(cur.month_label) + "</strong> can be held until you complete:</p>" + list(cur.items);
    }
    if (!html) return;
    // wait for any other dialog (a tour, what's new) to close first
    for (let i = 0; i < 40 && document.querySelector("dialog[open]"); i++) await new Promise(function (ok) { setTimeout(ok, 750); });
    const held = (r.body.held || []).some(function (h) { return !h.now_clear; });
    const d = appDialog(held ? "Your salary is held" : "Before your salary is paid", html +
      '<p class="list-sub">Only the administration can excuse something, for a good reason. Talk to them if a task or class here is not yours.</p>',
      [{ label: "I understand", run: function (_b, dlg) { dlg.close(); dlg.remove(); } }]);
    d.classList.add("payclear-dialog");
    // counted as seen for the day only once they close it (not if the page changes under it)
    const seen = function () { try { localStorage.setItem(key, "1"); } catch (e) { /* ignore */ } };
    d.addEventListener("close", seen);
    d.querySelectorAll("a").forEach(function (a) { a.addEventListener("click", seen); });
  }

  function loadingRowHtml(colspan, label) {
    return (
      '<tr><td colspan="' + colspan + '" class="loading-cell">' +
      '<div class="progress-ring small"></div><span>' + escapeHtml(label || "Loading\u2026") + "</span>" +
      "</td></tr>"
    );
  }

  // =========================================================================
  // ask(): an in-page dialog instead of the browser's prompt()/confirm().
  //   ask({title, intro, label, ok, danger, input: "text"|"number"|"none", value, min, required})
  //   -> Promise of the typed text (or true when input is "none"), or null if cancelled.
  // =========================================================================
  function ask(o) {
    o = o || {};
    return new Promise(function (resolve) {
      const d = document.createElement("dialog");
      d.className = "modal ask-dialog";
      d.setAttribute("aria-labelledby", "ask-title");
      const kind = o.input || "text";
      const field = kind === "none" ? "" :
        '<div class="form-field"><label for="ask-input">' + escapeHtml(o.label || "Reason (kept on record)") + "</label>" +
        (kind === "textarea" ? '<textarea id="ask-input" class="text-input" rows="3" maxlength="300"></textarea>'
          : kind === "select" ? '<select id="ask-input" class="select-input">' + (o.options || []).map(function (x) {
            return '<option value="' + escapeHtml(x.value) + '">' + escapeHtml(x.label) + "</option>"; }).join("") + "</select>"
          : '<input id="ask-input" class="text-input" type="' + (kind === "number" ? "number" : kind === "date" ? "date" : "text") + '"' + (kind === "number" ? ' step="0.01" inputmode="decimal"' : kind === "date" ? "" : ' maxlength="200"') + ">") + "</div>";
      d.innerHTML = '<div class="modal-body"><h2 id="ask-title">' + escapeHtml(o.title || "Are you sure?") + "</h2>" +
        (o.intro ? '<p class="cc-meta">' + escapeHtml(o.intro) + "</p>" : "") + field +
        '<p class="dash-alert error" role="alert" hidden></p>' +
        '<div class="form-actions"><button type="button" class="role-btn' + (o.danger ? " danger-btn" : "") + '" data-ask="yes">' + escapeHtml(o.ok || "OK") + "</button></div>" +
        '<button type="button" class="back-link modal-close-btn" data-ask="no">Cancel</button></div>';
      document.body.appendChild(d);
      const input = d.querySelector("#ask-input");
      const err = d.querySelector(".dash-alert");
      if (input && o.value != null) input.value = o.value;
      let done = false;
      function finish(v) { if (done) return; done = true; if (d.open) d.close(); d.remove(); resolve(v); }
      d.querySelector('[data-ask="no"]').addEventListener("click", function () { finish(null); });
      d.addEventListener("cancel", function (e) { e.preventDefault(); finish(null); });
      function accept() {
        if (!input) return finish(true);
        const v = input.value.trim();
        if (kind === "select") return finish(v);                  // a choice from the list ("" = the empty choice)
        const min = o.min == null ? (o.required === false ? 0 : 4) : o.min;
        if (kind === "number" ? (v === "" || isNaN(parseFloat(v))) : kind === "date" ? (o.required !== false && !v) : v.length < min) {
          err.textContent = kind === "number" ? "Enter an amount." : kind === "date" ? "Choose a date." : (min > 1 ? "Write a few words (at least " + min + " letters)." : "This is needed.");
          err.hidden = false; input.focus(); return;
        }
        finish(v);
      }
      d.querySelector('[data-ask="yes"]').addEventListener("click", accept);
      if (input) input.addEventListener("keydown", function (e) { if (e.key === "Enter" && input.tagName !== "TEXTAREA") { e.preventDefault(); accept(); } });
      d.showModal();
      (input || d.querySelector('[data-ask="yes"]')).focus();
    });
  }

  // Drop-in replacements for window.confirm / window.prompt (await them).
  function confirmDialog(message, okLabel) {
    return ask({ title: "Please confirm", intro: String(message || ""), ok: okLabel || "Yes, continue", input: "none" }).then(function (v) { return !!v; });
  }
  function promptText(message, value) {
    return ask({ title: "Please enter", label: String(message || ""), value: value == null ? "" : value, input: "text", required: false, min: 0 })
      .then(function (v) { return v === true ? "" : v; });
  }

  // Money shown the same way everywhere: Rs. 12,500 (paisa only when there are any).
  function formatMoney(v) {
    const n = Number(v || 0);
    const whole = Math.abs(n - Math.round(n)) < 0.005;
    return (n < 0 ? "\u2212" : "") + "Rs. " + Math.abs(n).toLocaleString("en-PK", { minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: 2 });
  }

  // Large amounts on the summary CARDS only (Settings -> Rules -> Display): full, K / M, or lakh / crore.
  // Tables, receipts and downloads never change. The exact figure stays on hover / long-press (title).
  const AMOUNT_STYLE = (function () {
    const m = document.querySelector('meta[name="amount-style"]');
    return (m && m.getAttribute("content")) || "full";
  })();
  function per(a, unit) { return String(Math.round(a / (unit / 100)) / 100); }       // 4,045,000 per 1e6 -> "4.05" (no float drift)
  function shortMoney(v, style) {
    style = style || AMOUNT_STYLE;
    const n = Number(v || 0), a = Math.abs(n), sign = n < 0 ? "\u2212" : "";
    if (style === "km") {
      if (a >= 1e9) return sign + "Rs. " + per(a, 1e9) + "B";
      if (a >= 1e6) return sign + "Rs. " + per(a, 1e6) + "M";
      if (a >= 1e4) return sign + "Rs. " + per(a, 1e3) + "K";
    } else if (style === "lakh") {
      if (a >= 1e7) return sign + "Rs. " + per(a, 1e7) + " crore";
      if (a >= 1e5) return sign + "Rs. " + per(a, 1e5) + " lakh";
    }
    return formatMoney(n);
  }
  const CARD_VALUES = ".kpi-value, .stat-value, .money-figs strong, .td-total b, .sec-tile b, .dash-stat-value, .mf-value";
  const CARD_NOTES = ".kpi-sub, .stat-sub, .stat-card small, .kpi small";
  const AMOUNT_RE = /([\u2212-]?)Rs\.?\s?([\d,]+(?:\.\d+)?)/g;
  function toNumber(sign, digits) { return (sign ? -1 : 1) * Number(digits.replace(/,/g, "")); }
  function shortenCards(root) {
    if (AMOUNT_STYLE === "full") return;
    (root || document).querySelectorAll(CARD_VALUES).forEach(function (el) {
      if (el.children.length || el.dataset.short === el.textContent) return;
      const text = el.textContent.trim(), m = /^([\u2212-]?)Rs\.?\s?([\d,]+(?:\.\d+)?)$/.exec(text);
      if (!m) return;
      const short = shortMoney(toNumber(m[1], m[2]));
      if (short === text) return;
      el.title = text; el.dataset.short = short; el.textContent = short;
    });
    (root || document).querySelectorAll(CARD_NOTES).forEach(function (el) {
      if (el.dataset.short === el.textContent) return;
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      let node, changed = false, full = el.textContent;
      while ((node = walker.nextNode())) {
        const next = node.nodeValue.replace(AMOUNT_RE, function (all, sign, digits) { return shortMoney(toNumber(sign, digits)); });
        if (next !== node.nodeValue) { node.nodeValue = next; changed = true; }
      }
      if (changed) { el.title = full.trim(); }
      el.dataset.short = el.textContent;
    });
  }
  if (AMOUNT_STYLE !== "full") {
    let queued = false;
    const run = function () { queued = false; shortenCards(document); };
    const watch = function () {
      new MutationObserver(function () { if (!queued) { queued = true; requestAnimationFrame(run); } })
        .observe(document.body, { childList: true, subtree: true, characterData: true });
      run();
    };
    if (document.body) watch(); else document.addEventListener("DOMContentLoaded", watch);
  }

  // Inputs that only have grey hint text get a real (spoken) label from it.
  function labelInputs(scope) {
    (scope || document).querySelectorAll("input:not([type=hidden]):not([type=checkbox]):not([type=radio]), select, textarea").forEach(function (el) {
      if (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.closest("label")) return;
      if (el.id && document.querySelector('label[for="' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) + '"]')) return;
      let text = el.getAttribute("placeholder") || el.getAttribute("title") || "";
      if (!text && el.tagName === "SELECT" && el.options.length) text = (el.options[0].textContent || "").replace(/^[\s\u2014-]+|[\s\u2014-]+$/g, "");
      if (!text && el.type === "file") text = "Choose a file";
      if (!text && el.id) text = el.id.replace(/[-_]+/g, " ");
      if (text) el.setAttribute("aria-label", text.trim());
    });
  }
  document.addEventListener("DOMContentLoaded", function () { labelInputs(document); });
  document.addEventListener("vistadmin:ready", function () { setTimeout(function () { labelInputs(document); }, 0); });

  return {
    withLateFine: withLateFine,
    ask: ask,
    confirm: confirmDialog,
    promptText: promptText,
    formatMoney: formatMoney,
    shortMoney: shortMoney,
    labelInputs: labelInputs,
    fetchJson: fetchJson,
    insertSkeletons: insertSkeletons,
    downloadFile: downloadFile,
    showTab: showTab,
    toast: toast,
    escapeHtml: escapeHtml,
    formatDateTime: formatDateTime,
    formatDateLong: formatDateLong,
    formatTimeShort: formatTimeShort,
    showError: showError,
    clearError: clearError,
    initShell: initShell,
    loadingRowHtml: loadingRowHtml,
  };
})();

document.addEventListener("DOMContentLoaded", function () {
  window.VistAdmin.initShell().catch(function () {
    const authGate = document.getElementById("auth-gate");
    if (authGate) authGate.textContent = "Something went wrong loading this page. Please refresh.";
  });
});