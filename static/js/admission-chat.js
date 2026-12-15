/* The admission bot's chat window: the corner button on the sign-in page, or the full page at /admissions-chat.
   Markup: templates/_admission_chat.html. Talks to POST /api/v1/admission-bot/chat; the server keeps the chat's
   state, this page keeps only the chat's id (so a reload carries on). Bot text is shown with textContent only. */
(function () {
  "use strict";
  const root = document.getElementById("abc");
  if (!root) return;
  const page = root.getAttribute("data-mode") === "page";
  const channel = root.getAttribute("data-channel") || "web";
  const panel = root.querySelector(".abc-panel");
  const log = root.querySelector(".abc-log");
  const form = root.querySelector(".abc-form");
  const input = root.querySelector(".abc-input");
  const sendBtn = root.querySelector(".abc-send");
  const launcher = root.querySelector(".abc-launcher");
  const KEY = "va-admission-chat:" + channel;

  const accent = root.getAttribute("data-accent") || "";
  if (/^#[0-9a-fA-F]{6}$/.test(accent)) root.style.setProperty("--abc-accent", accent);

  function load() { try { return window.localStorage.getItem(KEY) || null; } catch (e) { return null; } }
  function save(v) { try { if (v) window.localStorage.setItem(KEY, v); else window.localStorage.removeItem(KEY); } catch (e) { /* private mode */ } }

  let session = load();
  let started = false;
  let busy = false;

  // ---------------------------------------------------------------- drawing
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function scrollDown() { log.scrollTop = log.scrollHeight; }

  // links and phone numbers in the bot's text become tappable; everything else stays plain text
  const LINKS = /(https?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)])|(\+?\d[\d -]{7,}\d)/g;
  function fill(node, text) {
    let last = 0;
    String(text).replace(LINKS, function (m, url, phone, at) {
      if (phone && phone.replace(/\D/g, "").length < 10) return m;     // a date range or year, not a phone number
      if (at > last) node.appendChild(document.createTextNode(text.slice(last, at)));
      const a = el("a", null, m);
      if (url) { a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
      else { a.href = "tel:" + phone.replace(/[^\d+]/g, ""); }
      node.appendChild(a);
      last = at + m.length;
      return m;
    });
    if (last < text.length) node.appendChild(document.createTextNode(text.slice(last)));
  }
  function time() {
    try { return new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); } catch (e) { return ""; }
  }
  function bubble(who, text) {
    const row = el("div", "abc-row abc-" + who);
    const b = el("div", "abc-bubble");
    if (who === "bot") fill(b, text); else b.textContent = text;
    b.appendChild(el("span", "abc-time", time()));
    row.appendChild(b);
    log.appendChild(row);
    return row;
  }
  function retireOptions() {
    log.querySelectorAll(".abc-options").forEach(function (o) { o.remove(); });
  }
  function options(labels) {
    if (!labels || !labels.length) return;
    const wrap = el("div", "abc-options");
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", "Choose an option");
    labels.forEach(function (label, i) {
      const b = el("button", "abc-option", label);
      b.type = "button";
      b.addEventListener("click", function () { choose(i + 1, label); });
      wrap.appendChild(b);
    });
    log.appendChild(wrap);
  }
  function typing(on) {
    const t = log.querySelector(".abc-typing");
    if (on && !t) {
      const row = el("div", "abc-row abc-bot abc-typing");
      row.setAttribute("aria-label", "Typing");
      const b = el("div", "abc-bubble");
      for (let i = 0; i < 3; i++) b.appendChild(el("i"));
      row.appendChild(b);
      log.appendChild(row);
      scrollDown();
    } else if (!on && t) t.remove();
  }
  function note(text) { log.appendChild(el("p", "abc-note", text)); scrollDown(); }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  // ---------------------------------------------------------------- talking
  async function post(body) {
    try {
      const r = await fetch("/api/v1/admission-bot/chat", {
        method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify(body),
      });
      const data = await r.json().catch(function () { return null; });
      return { ok: r.ok, status: r.status, body: data };
    } catch (e) { return { ok: false, status: 0, body: null }; }
  }

  async function turn(extra) {
    if (busy) return;
    busy = true;
    sendBtn.disabled = true;
    retireOptions();
    typing(true);
    const body = Object.assign({ session: session, channel: channel }, extra);
    const [res] = await Promise.all([post(body), wait(450)]);
    typing(false);
    busy = false;
    sendBtn.disabled = false;
    if (!res.ok) {
      const msg = res.body && res.body.error && res.body.error.message;
      note(res.status === 429 ? (msg || "Too many messages. Please wait a minute.") :
        res.status === 0 ? "You seem to be offline. Check your connection and try again." : "Sorry, something went wrong. Please try again.");
      return;
    }
    const d = res.body || {};
    if (d.live === false) { note("The admissions chat isn't available right now. Please contact the admissions office."); return; }
    if (d.session && d.session !== session) { session = d.session; save(session); }
    const msgs = d.messages || [];
    for (let i = 0; i < msgs.length; i++) {
      if (i > 0) { typing(true); await wait(350); typing(false); }
      bubble("bot", msgs[i].text || "");
      if (i === msgs.length - 1) options(msgs[i].options);
      scrollDown();
    }
  }

  function choose(n, label) {
    if (busy) return;
    bubble("me", label);
    scrollDown();
    turn({ choice: n });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    const text = input.value.trim();
    if (!text || busy) return;
    input.value = "";
    bubble("me", text);
    scrollDown();
    turn({ text: text });
  });

  root.querySelector(".abc-restart").addEventListener("click", function () {
    if (busy) return;
    session = null;
    save(null);
    log.textContent = "";
    turn({});
  });

  function start() {
    if (started) return;
    started = true;
    turn({});
  }

  // ---------------------------------------------------------------- opening and closing (sign-in page)
  function open() {
    panel.hidden = false;
    root.classList.add("is-open");
    if (launcher) launcher.setAttribute("aria-expanded", "true");
    start();
    if (!window.matchMedia("(max-width: 600px)").matches) input.focus();
  }
  function close() {
    panel.hidden = true;
    root.classList.remove("is-open");
    if (launcher) { launcher.setAttribute("aria-expanded", "false"); launcher.focus(); }
  }
  if (page) {
    start();
  } else {
    launcher.addEventListener("click", function () { if (panel.hidden) open(); else close(); });
    root.querySelector(".abc-close").addEventListener("click", close);
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    if (/[?&]chat=1\b/.test(window.location.search)) open();
  }
})();
