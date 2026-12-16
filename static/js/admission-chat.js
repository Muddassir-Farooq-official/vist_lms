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
  const fileIn = root.querySelector(".abc-file");
  const embed = root.getAttribute("data-embed") === "1";
  const KEY = "va-admission-chat:" + channel;
  const SRC = (function () {                     // campaign (?src=facebook) or "website" when shown on the institute's own site
    try { const v = new URLSearchParams(window.location.search).get("src"); return v ? v.slice(0, 40) : embed ? "website" : null; } catch (e) { return null; }
  })();

  const accent = root.getAttribute("data-accent") || "";
  if (/^#[0-9a-fA-F]{6}$/.test(accent)) root.style.setProperty("--abc-accent", accent);

  function load() { try { return window.localStorage.getItem(KEY) || null; } catch (e) { return null; } }
  function save(v) { try { if (v) window.localStorage.setItem(KEY, v); else window.localStorage.removeItem(KEY); } catch (e) { /* private mode */ } }

  let session = load();
  let started = false;
  let busy = false;
  let expect = "";                               // what the last question wants: phone, cnic, email, code, marks
  let liveAfter = 0, liveTimer = null, liveOn = false;

  // ---------------------------------------------------------------- drawing
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function scrollDown() { log.scrollTop = log.scrollHeight; }

  // links and phone numbers in the bot's text become tappable; everything else stays plain text
  // a phone is a whole Pakistani number on its own (0300-1234567, +92 300 1234567, 0992-383838), never part of an IBAN,
  // an account number or a transaction ID
  const LINKS = /(https?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)])|(?<![\w-])(\+92[ -]?3\d{2}[ -]?\d{7}|03\d{2}-?\d{7}|0\d{2,3}-\d{6,8})(?![\w-])/g;
  function fill(node, text) {
    let last = 0;
    String(text).replace(LINKS, function (m, url, phone, at) {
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
  function options(labels, urls, upload) {
    if ((!labels || !labels.length) && !upload) return;
    const wrap = el("div", "abc-options");
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", "Choose an option");
    if (upload) {
      const u = el("button", "abc-option abc-upload", "📎 Upload " + upload.label);
      u.type = "button";
      u.addEventListener("click", function () { fileIn.setAttribute("accept", upload.accept || "image/jpeg,image/png,application/pdf"); fileIn.click(); });
      wrap.appendChild(u);
    }
    (labels || []).forEach(function (label, i) {
      const url = urls && urls[i];
      if (url) {
        const a = el("a", "abc-option abc-link", label);
        a.href = url; a.target = "_blank"; a.rel = "noopener";
        wrap.appendChild(a);
        return;
      }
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

  // the answer box fits the question: number pad for phones, CNIC and codes, email keyboard, and the dashes put in as you type
  const INPUTS = {
    phone: { mode: "tel", hint: "0300-1234567", max: 16 }, cnic: { mode: "numeric", hint: "12345-1234567-1", max: 15 },
    email: { mode: "email", hint: "name@gmail.com", max: 120 }, code: { mode: "numeric", hint: "6-digit code", max: 6 },
    marks: { mode: "text", hint: "e.g. 870/1100 or 79%", max: 30 }, number: { mode: "decimal", hint: "", max: 20 }
  };
  function setExpect(kind) {
    expect = INPUTS[kind] ? kind : "";
    const c = INPUTS[expect];
    input.setAttribute("inputmode", c ? c.mode : "text");
    input.setAttribute("autocomplete", expect === "email" ? "email" : expect === "phone" ? "tel" : expect === "code" ? "one-time-code" : "off");
    input.setAttribute("type", expect === "email" ? "email" : "text");
    input.placeholder = c && c.hint ? c.hint : liveOn ? "Type your message to the officer" : "Type a question, or tap an option";
    input.maxLength = c ? c.max : 500;
  }
  function shape(v) {
    const d = v.replace(/\D/g, "");
    if (expect === "cnic") return d.length > 12 ? d.slice(0, 5) + "-" + d.slice(5, 12) + "-" + d.slice(12, 13) : d.length > 5 ? d.slice(0, 5) + "-" + d.slice(5) : d;
    if (expect === "phone" && /^03/.test(d) && !/^\+/.test(v)) return d.length > 4 ? d.slice(0, 4) + "-" + d.slice(4, 11) : d;
    if (expect === "code") return d.slice(0, 6);
    return v;
  }
  input.addEventListener("input", function () {
    if (expect !== "cnic" && expect !== "phone" && expect !== "code") return;
    const v = shape(input.value);
    if (v !== input.value) input.value = v;
  });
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
    if (!session && SRC) body.src = SRC;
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
    show(res.body || {});
  }

  async function show(d) {
    if (d.live === false) { note("The admissions chat isn't available right now. Please contact the admissions office."); return; }
    if (d.session && d.session !== session) { session = d.session; save(session); }
    const msgs = d.messages || [];
    for (let i = 0; i < msgs.length; i++) {
      if (i > 0) { typing(true); await wait(350); typing(false); }
      bubble("bot", msgs[i].text || "");
      if (i === msgs.length - 1) { options(msgs[i].options, msgs[i].urls, msgs[i].upload); setExpect(msgs[i].input); }
      scrollDown();
    }
    live((d.chat || {}).mode === "live");
  }

  // ---------------------------------------------------------------- live chat: the officer's replies arrive by themselves
  function live(on) {
    if (on === liveOn) return;
    liveOn = on;
    clearTimeout(liveTimer);
    setExpect(expect);
    if (on) { liveAfter = 0; poll(); }
  }
  async function poll() {
    if (!liveOn || !session) return;
    try {
      const r = await fetch("/api/v1/admission-bot/chat/updates?session=" + encodeURIComponent(session) + "&channel=" + channel + "&after=" + liveAfter,
        { credentials: "same-origin" });
      const d = await r.json();
      (d.messages || []).forEach(function (m) {
        const row = bubble("staff", m.text);
        row.querySelector(".abc-bubble").insertBefore(el("span", "abc-who-staff", "Admission officer"), row.querySelector(".abc-bubble").firstChild);
      });
      if ((d.messages || []).length) scrollDown();
      liveAfter = d.last || liveAfter;
      if (d.live === "ENDED") { liveOn = false; setExpect(""); return; }
    } catch (e) { /* offline for a moment: try again */ }
    liveTimer = setTimeout(poll, 4000);
  }

  // ---------------------------------------------------------------- uploads (documents, the payment screenshot)
  fileIn.addEventListener("change", async function () {
    const f = fileIn.files && fileIn.files[0];
    fileIn.value = "";
    if (!f || busy) return;
    if (["image/jpeg", "image/png", "application/pdf"].indexOf(f.type) < 0) { note("Please choose a JPG, PNG or PDF file."); return; }
    if (f.size > 5 * 1024 * 1024) { note("That file is bigger than 5 MB. Please send a smaller photo or PDF."); return; }
    bubble("me", "📎 " + f.name);
    scrollDown();
    busy = true; sendBtn.disabled = true;
    retireOptions();
    typing(true);
    const fd = new FormData();
    fd.append("session", session || ""); fd.append("channel", channel); fd.append("file", f, f.name);
    let res;
    try {
      const r = await fetch("/api/v1/admission-bot/chat/upload", { method: "POST", body: fd, credentials: "same-origin" });
      res = { ok: r.ok, status: r.status, body: await r.json().catch(function () { return null; }) };
    } catch (e) { res = { ok: false, status: 0, body: null }; }
    typing(false);
    busy = false; sendBtn.disabled = false;
    if (!res.ok) {
      note((res.body && res.body.error && res.body.error.message) || "The file couldn't be sent. Please try again.");
      turn({ text: "upload" });           // shows the upload button again
      return;
    }
    show(res.body);
  });

  function choose(n, label) {
    if (busy) return;
    clearTimeout(liveTimer);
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
    if (embed) { try { window.parent.postMessage({ abc: "close" }, "*"); } catch (e) { /* not in a frame */ } return; }
    panel.hidden = true;
    root.classList.remove("is-open");
    if (launcher) { launcher.setAttribute("aria-expanded", "false"); launcher.focus(); }
  }
  if (page) {
    start();
    if (embed) root.querySelector(".abc-close").addEventListener("click", close);
  } else {
    launcher.addEventListener("click", function () { if (panel.hidden) open(); else close(); });
    root.querySelector(".abc-close").addEventListener("click", close);
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    if (/[?&]chat=1\b/.test(window.location.search)) open();
  }
})();
