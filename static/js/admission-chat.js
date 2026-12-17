/* The admission bot's chat window: the corner button on the sign-in page, or the full page at /admissions-chat.
   Markup: templates/_admission_chat.html. Talks to POST /api/v1/admission-bot/chat; the server keeps the chat's
   state, this page keeps only the chat's id (so a reload carries on). Bot text is shown with textContent only.
   Two styles share the same markup: "whatsapp" (bubbles with tails, reply buttons under the message, the application
   form opens as a sheet from the bottom) and "classic". The ⋮ menu switches; the choice is kept on this device. */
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
  const camIn = root.querySelector(".abc-cam");
  const attachBtn = root.querySelector(".abc-attach");
  const camBtn = root.querySelector(".abc-camera");
  const statusEl = root.querySelector(".abc-status");
  const statusIdle = statusEl ? statusEl.textContent : "";
  const embed = root.getAttribute("data-embed") === "1";
  const KEY = "va-admission-chat:" + channel;
  const VIEW_KEY = "va-admission-chat:view";
  const SRC = (function () {                     // campaign (?src=facebook) or "website" when shown on the institute's own site
    try { const v = new URLSearchParams(window.location.search).get("src"); return v ? v.slice(0, 40) : embed ? "website" : null; } catch (e) { return null; }
  })();

  const accent = root.getAttribute("data-accent") || "";
  if (/^#[0-9a-fA-F]{6}$/.test(accent)) root.style.setProperty("--abc-accent", accent);

  function load(k) { try { return window.localStorage.getItem(k) || null; } catch (e) { return null; } }
  function save(k, v) { try { if (v) window.localStorage.setItem(k, v); else window.localStorage.removeItem(k); } catch (e) { /* private mode */ } }

  let session = load(KEY);
  let started = false;
  let busy = false;
  let expect = "";                               // what the last question wants: phone, cnic, email, code, marks
  let pendingUpload = null;                      // {kind, label, accept} while the bot is waiting for a file
  let liveAfter = 0, liveTimer = null, liveOn = false;
  let view = "whatsapp";

  // ---------------------------------------------------------------- style: whatsapp, easy or classic
  const VIEWS = ["whatsapp", "easy", "cards", "classic"];
  function setView(v, remember) {
    view = VIEWS.indexOf(v) >= 0 ? v : "whatsapp";
    root.classList.remove("abc-view-whatsapp", "abc-view-easy", "abc-view-classic");
    root.classList.add("abc-view-" + view);
    root.querySelectorAll(".abc-menu-item[data-view]").forEach(function (b) {
      b.setAttribute("aria-checked", b.getAttribute("data-view") === view ? "true" : "false");
    });
    if (remember) save(VIEW_KEY, view);
  }
  setView(load(VIEW_KEY) || root.getAttribute("data-view") || "whatsapp", false);

  // ---------------------------------------------------------------- the chat's own words in English or Urdu (Easy mode's
  // اردو button). The bot's answers stay as the admissions office wrote them.
  const LANG_KEY = "va-admission-chat:lang";
  let lang = load(LANG_KEY) === "ur" ? "ur" : "en";
  const T = {
    en: { style: "Chat style", v_whatsapp: "WhatsApp style", v_easy: "Easy mode (big buttons)", v_classic: "Classic style", restart: "Start again",
      foot: "Never share a password or bank PIN in this chat. The admissions office will never ask for one.",
      more: "More options", more_title: "Choose an option", clear: "Clear", listen: "Listen", langBtn: "اردو",
      type: "Type here", officer: "Type your message to the officer",
      h_phone: "Type your mobile number, like 0300-1234567, then press Send.", h_cnic: "Type the 13 digits of the CNIC or B-form, then press Send.",
      h_email: "Type your email, like ali@gmail.com, then press Send.", h_code: "Type the 6-digit code we emailed you, then press Send.",
      h_marks: "Type your marks, like 870/1100, then press Send.", h_number: "Type the number, then press Send.",
      h_text: "Tap a button, or type your answer and press Send.", locked: "You can send photos and files when the bot asks for a document.",
      wa: "Continue on WhatsApp", track: "Where your application is", v_cards: "Form cards", later: "Continue later",
      photo: "Take photo", file: "Choose file",
      dark: "This photo looks too dark. The office may not be able to read it.", blurry: "This photo looks blurry. The office may not be able to read it.",
      retake: "Take it again", anyway: "Send anyway" },
    ur: { style: "چیٹ کا انداز", v_whatsapp: "واٹس ایپ جیسا", v_easy: "آسان (بڑے بٹن)", v_classic: "سادہ", restart: "دوبارہ شروع کریں",
      foot: "اس چیٹ میں کبھی پاس ورڈ یا بینک PIN نہ بتائیں۔ داخلہ دفتر کبھی نہیں پوچھے گا۔",
      more: "مزید آپشن", more_title: "ایک آپشن چنیں", clear: "صاف", listen: "سنیں", langBtn: "English",
      type: "یہاں لکھیں", officer: "افسر کے لیے اپنا پیغام لکھیں",
      h_phone: "اپنا موبائل نمبر لکھیں، جیسے 0300-1234567، پھر بھیجیں دبائیں۔", h_cnic: "شناختی کارڈ یا ب فارم کے 13 ہندسے لکھیں، پھر بھیجیں دبائیں۔",
      h_email: "اپنا ای میل لکھیں، جیسے ali@gmail.com، پھر بھیجیں دبائیں۔", h_code: "ای میل میں آیا 6 ہندسوں کا کوڈ لکھیں، پھر بھیجیں دبائیں۔",
      h_marks: "اپنے نمبر لکھیں، جیسے 870/1100، پھر بھیجیں دبائیں۔", h_number: "نمبر لکھیں، پھر بھیجیں دبائیں۔",
      h_text: "کوئی بٹن دبائیں، یا اپنا جواب لکھ کر بھیجیں دبائیں۔", locked: "جب بوٹ کوئی دستاویز مانگے تب تصویر یا فائل بھیج سکتے ہیں۔",
      wa: "واٹس ایپ پر بات کریں", track: "آپ کی درخواست کہاں تک پہنچی", v_cards: "فارم کارڈ", later: "بعد میں جاری رکھیں",
      photo: "تصویر لیں", file: "فائل چنیں",
      dark: "یہ تصویر بہت اندھیری ہے۔ دفتر شاید اسے پڑھ نہ سکے۔", blurry: "یہ تصویر دھندلی ہے۔ دفتر شاید اسے پڑھ نہ سکے۔",
      retake: "دوبارہ تصویر لیں", anyway: "پھر بھی بھیجیں" }
  };
  function tx(key) { return T[lang][key] || T.en[key] || ""; }
  const langBtn = root.querySelector(".abc-lang");
  function applyLang() {
    root.querySelectorAll("[data-t]").forEach(function (n) { n.textContent = tx(n.getAttribute("data-t")); n.setAttribute("dir", lang === "ur" ? "rtl" : "ltr"); });
    root.classList.toggle("abc-ur", lang === "ur");
    if (langBtn) { langBtn.textContent = tx("langBtn"); langBtn.setAttribute("lang", lang === "ur" ? "en" : "ur"); }
    log.querySelectorAll(".abc-more span").forEach(function (n) { n.textContent = tx("more"); });
    log.querySelectorAll(".abc-say").forEach(function (n) { n.setAttribute("aria-label", tx("listen")); n.title = tx("listen"); });
    const side = root.querySelector('.abc-key[data-key="side"]');
    if (side && expect !== "marks") side.textContent = tx("clear");
    setExpect(expect);
  }
  if (langBtn) langBtn.addEventListener("click", function () { lang = lang === "ur" ? "en" : "ur"; save(LANG_KEY, lang); applyLang(); });

  // read a message aloud (Easy mode): the phone's own voice; Urdu text with an Urdu voice when the phone has one
  function speak(text) {
    try {
      const s = window.speechSynthesis;
      if (!s) return;
      s.cancel();
      const u = new window.SpeechSynthesisUtterance(String(text).replace(/https?:\/\/\S+/g, ""));
      u.lang = /[\u0600-\u06FF]/.test(text) ? "ur-PK" : "en-US";
      u.rate = 0.9;
      s.speak(u);
    } catch (e) { /* no voice on this device */ }
  }

  // ---------------------------------------------------------------- drawing
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  const SVG = "http://www.w3.org/2000/svg";
  function icon(paths, opts) {                    // a small inline icon: paths are "d" strings, drawn with the text colour
    const s = document.createElementNS(SVG, "svg");
    s.setAttribute("viewBox", (opts && opts.box) || "0 0 24 24");
    s.setAttribute("aria-hidden", "true");
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", (opts && opts.w) || "2");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("stroke-linejoin", "round");
    paths.forEach(function (d) { const p = document.createElementNS(SVG, "path"); p.setAttribute("d", d); s.appendChild(p); });
    return s;
  }
  const IC = {
    reply: ["M9 14 4 9l5-5", "M4 9h10.5a5.5 5.5 0 0 1 0 11H11"],
    form: ["M6 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z", "M8 8h8M8 12h8M8 16h5"],
    link: ["M14 3h7v7", "M10 14 21 3", "M18 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h5"],
    clip: ["m21 11-8.6 8.6a5 5 0 0 1-7-7L14 4a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4L16 7"],
    ticks: ["m1 6 3 3 6-7", "M6 9l1 1 6-8"],
    chev: ["m9 6 6 6-6 6"]
  };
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
  function lastRowWho() {
    for (let n = log.lastElementChild; n; n = n.previousElementSibling) {
      if (n.classList.contains("abc-options")) return "";             // reply buttons end a group
      if (n.classList.contains("abc-row") && !n.classList.contains("abc-typing")) {
        return n.classList.contains("abc-me") ? "me" : n.classList.contains("abc-staff") ? "staff" : "bot";
      }
      if (n.classList.contains("abc-note")) return "";
    }
    return "";
  }
  function bubble(who, text, card) {
    const row = el("div", "abc-row abc-" + who);
    if (lastRowWho() !== who) row.classList.add("abc-first");      // the first of a group gets the tail
    const b = el("div", "abc-bubble");
    if (card) b.appendChild(card);
    const body = el("span", "abc-text");
    if (who === "me") body.textContent = text; else fill(body, text);
    b.appendChild(body);
    if (who !== "me") {
      const say = el("button", "abc-say");
      say.type = "button";
      say.setAttribute("aria-label", tx("listen"));
      say.title = tx("listen");
      say.appendChild(icon(["M11 5 6 9H3v6h3l5 4V5z", "M15.5 8.5a5 5 0 0 1 0 7", "M18.5 5.5a9 9 0 0 1 0 13"]));
      say.addEventListener("click", function () { speak(text); });
      b.appendChild(say);
    }
    const tm = el("span", "abc-time", time());
    if (who === "me") { const k = icon(IC.ticks, { box: "0 0 16 11", w: "1.6" }); k.setAttribute("class", "abc-ticks"); tm.appendChild(k); }
    b.appendChild(tm);
    row.appendChild(b);
    log.appendChild(row);
    return row;
  }
  function retireOptions() {
    log.querySelectorAll(".abc-options").forEach(function (o) { o.remove(); });
  }
  function optionButton(label, kind, onClick) {
    const b = el("button", "abc-option" + (kind ? " abc-" + kind : ""));
    b.type = "button";
    b.appendChild(icon(kind === "formbtn" ? IC.form : kind === "upload" ? IC.clip : IC.reply));
    b.appendChild(el("span", null, label));
    b.addEventListener("click", onClick);
    return b;
  }
  function options(labels, urls, upload, frm, more) {
    if ((!labels || !labels.length) && !upload && !frm) return;
    const wrap = el("div", "abc-options");
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", "Choose an option");
    if (frm) wrap.appendChild(optionButton(frm.button || "Fill the form", "formbtn", function () { openSheet(0); }));
    if (upload && view === "cards") {                  // Form cards: a big card with the two ways to send it
      const card = el("div", "abc-upcard");
      card.appendChild(el("b", null, upload.label));
      const two = el("div", "abc-upcard-two");
      const cam = el("button", "abc-upcard-btn"); cam.type = "button";
      cam.appendChild(icon(["M3 8a2 2 0 0 1 2-2h2l2-2h6l2 2h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z", "M12 9a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"]));
      cam.appendChild(el("span", null, tx("photo")));
      cam.addEventListener("click", function () { pick(camIn); });
      const file = el("button", "abc-upcard-btn"); file.type = "button";
      file.appendChild(icon(IC.clip));
      file.appendChild(el("span", null, tx("file")));
      file.addEventListener("click", function () { pick(fileIn); });
      two.appendChild(cam); two.appendChild(file);
      card.appendChild(two);
      wrap.appendChild(card);
    } else if (upload) wrap.appendChild(optionButton("Upload " + upload.label, "upload", function () { pick(fileIn); }));
    (labels || []).forEach(function (label, i) {
      const url = urls && urls[i];
      if (url) {
        const a = el("a", "abc-option abc-link");
        a.href = url; a.target = "_blank"; a.rel = "noopener";
        a.appendChild(icon(IC.link));
        a.appendChild(el("span", null, label));
        wrap.appendChild(a);
        return;
      }
      if (more && i >= more) return;                 // under "More options"
      wrap.appendChild(optionButton(label, "", function () { choose(i + 1, label); }));
    });
    if (more && labels.length > more) {
      wrap.classList.add("is-menu");
      const rest = labels.map(function (label, i) { return { label: label, n: i + 1, url: urls && urls[i] }; }).slice(more);
      const b = optionButton(tx("more"), "more", function () { openList(rest); });
      b.replaceChild(icon(["M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"]), b.firstChild);
      wrap.appendChild(b);
    }
    log.appendChild(wrap);
  }
  // "Continue on WhatsApp": the institute's WhatsApp, with the applicant's reference already typed when we know it
  const WA = /^923\d{9}$/.test(root.getAttribute("data-wa") || "") ? root.getAttribute("data-wa") : "";
  let waText = "";
  function waLink() {
    return "https://wa.me/" + WA + "?text=" + encodeURIComponent(waText || "Assalam o Alaikum. I have a question about admission.");
  }
  // where an application is up to: a small timeline (done, now, still to come, needs attention)
  function trackCard(steps) {
    const box = el("div", "abc-track");
    box.appendChild(el("b", "abc-track-h", tx("track")));
    const ol = el("ol");
    steps.forEach(function (s) {
      const li = el("li", "is-" + (["done", "now", "todo", "fail"].indexOf(s.state) >= 0 ? s.state : "todo"));
      const mark = el("i");
      mark.setAttribute("aria-hidden", "true");
      if (s.state === "done") mark.appendChild(icon(["M20 6 9 17l-5-5"], { w: "3" }));
      else if (s.state === "fail") mark.textContent = "!";
      li.appendChild(mark);
      const txt = el("span");
      txt.appendChild(el("span", "abc-track-l", s.label));
      if (s.note) txt.appendChild(el("small", null, s.note));
      li.appendChild(txt);
      li.setAttribute("aria-label", s.label + ": " + ({ done: "done", now: "now", todo: "still to come", fail: "needs attention" }[s.state] || "") + (s.note ? ", " + s.note : ""));
      ol.appendChild(li);
    });
    box.appendChild(ol);
    return box;
  }

  function typing(on) {
    const t = log.querySelector(".abc-typing");
    if (statusEl) statusEl.textContent = on ? "typing…" : statusIdle;
    if (on && !t) {
      const row = el("div", "abc-row abc-bot abc-typing abc-first");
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
    input.placeholder = c && c.hint ? c.hint : liveOn ? tx("officer") : view === "whatsapp" ? "Message" : view === "easy" ? tx("type") : view === "cards" ? "Type a question" : "Type a question, or tap an option";
    input.maxLength = c ? c.max : 500;
    // Easy mode: a line saying what to type, and the big number pad for numbers (the phone's keyboard stays away)
    const padOn = view === "easy" && PAD_KINDS.indexOf(expect) >= 0;
    root.classList.toggle("abc-pad-on", padOn);
    input.readOnly = padOn;
    if (padOn) input.setAttribute("inputmode", "none");
    const side = root.querySelector('.abc-key[data-key="side"]');
    if (side) side.textContent = expect === "marks" ? "/" : tx("clear");
    if (hintEl) {
      hintEl.textContent = view === "easy" && !liveOn ? tx("h_" + (expect || "text")) : "";
      hintEl.setAttribute("dir", lang === "ur" ? "rtl" : "ltr");
    }
  }
  const PAD_KINDS = ["phone", "cnic", "code", "marks", "number"];
  const hintEl = root.querySelector(".abc-hint");
  root.querySelectorAll(".abc-key").forEach(function (k) {
    k.addEventListener("click", function () {
      const key = k.getAttribute("data-key");
      let v = input.value;
      if (key === "back") v = v.replace(/-$/, "").slice(0, -1);
      else if (key === "side") v = expect === "marks" ? (v.indexOf("/") < 0 && v ? v + "/" : v) : "";
      else if (v.replace(/\D/g, "").length < (expect === "cnic" ? 13 : expect === "phone" ? 11 : expect === "code" ? 6 : 12)) v += key;
      input.value = expect === "phone" || expect === "cnic" || expect === "code" ? shape(v, expect) : v;
    });
  });
  function shape(v, kind) {
    const d = v.replace(/\D/g, "");
    if (kind === "cnic") return d.length > 12 ? d.slice(0, 5) + "-" + d.slice(5, 12) + "-" + d.slice(12, 13) : d.length > 5 ? d.slice(0, 5) + "-" + d.slice(5) : d;
    if (kind === "phone" && /^03/.test(d) && !/^\+/.test(v)) return d.length > 4 ? d.slice(0, 4) + "-" + d.slice(4, 11) : d;
    if (kind === "code") return d.slice(0, 6);
    return v;
  }
  input.addEventListener("input", function () {
    if (expect !== "cnic" && expect !== "phone" && expect !== "code") return;
    const v = shape(input.value, expect);
    if (v !== input.value) input.value = v;
  });
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  // ---------------------------------------------------------------- attach and camera: open only when the bot asks for a file
  function setUpload(u) {
    pendingUpload = u || null;
    [attachBtn, camBtn].forEach(function (b) {
      if (!b) return;
      b.setAttribute("aria-disabled", pendingUpload ? "false" : "true");
      b.classList.toggle("is-locked", !pendingUpload);
    });
  }
  function pick(inp) {
    if (!pendingUpload) {
      note(tx("locked"));
      return;
    }
    if (inp === fileIn) inp.setAttribute("accept", pendingUpload.accept || "image/jpeg,image/png,application/pdf");
    inp.click();
  }
  if (attachBtn) attachBtn.addEventListener("click", function () { pick(fileIn); });
  if (camBtn) camBtn.addEventListener("click", function () { pick(camIn); });
  setUpload(null);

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
    setUpload(null);
    typing(true);
    const body = Object.assign({ session: session, channel: channel, forms: view === "whatsapp" || view === "cards" }, extra);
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

  let currentForm = null;                         // the application form sent last, while it can still be filled
  async function show(d) {
    if (d.live === false) { note("The admissions chat isn't available right now. Please contact the admissions office."); return; }
    if (d.session && d.session !== session) { session = d.session; save(KEY, session); }
    const msgs = d.messages || [];
    currentForm = null;
    for (let i = 0; i < msgs.length; i++) {
      if (i > 0) { typing(true); await wait(350); typing(false); }
      const row = bubble("bot", msgs[i].text || "");
      if (msgs[i].track) row.querySelector(".abc-bubble").insertBefore(trackCard(msgs[i].track), row.querySelector(".abc-say"));
      if (msgs[i].wa_text) {
        waText = msgs[i].wa_text;
        if (WA) {                                      // inside the message, so it stays when the buttons below go
          const a = el("a", "abc-wa-link");
          a.href = waLink(); a.target = "_blank"; a.rel = "noopener";
          a.appendChild(icon(["M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12Z", "M9 9.5c0 3 2.5 5.5 5.5 5.5l1-1.5-2-1-1 1a3.5 3.5 0 0 1-2-2l1-1-1-2z"]));
          a.appendChild(el("span", null, tx("wa")));
          row.querySelector(".abc-bubble").insertBefore(a, row.querySelector(".abc-say"));
        }
      }
      if (i === msgs.length - 1) {
        currentForm = msgs[i].form || null;
        options(msgs[i].options, msgs[i].urls, msgs[i].upload, currentForm, msgs[i].more || 0);
        setExpect(msgs[i].input);
        setUpload(msgs[i].upload);
      }
      scrollDown();
    }
    live((d.chat || {}).mode === "live");
    if (currentForm && currentForm.fields.some(function (f) { return f.error; })) openSheet(-1);
    else if (currentForm && view === "cards") openSheet(0);     // Form cards: the form opens by itself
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
  async function sendFile(inp) {
    const f = inp.files && inp.files[0];
    inp.value = "";
    if (!f || busy) return;
    if (["image/jpeg", "image/png", "application/pdf"].indexOf(f.type) < 0) { note("Please choose a JPG, PNG or PDF file."); return; }
    if (f.size > 5 * 1024 * 1024) { note("That file is bigger than 5 MB. Please send a smaller photo or PDF."); return; }
    if (f.type !== "application/pdf") {
      const q = await photoQuality(f);
      if (q) { askRetake(inp, f, q); return; }
    }
    await upload(f);
  }
  // A quick look at a photo before it is sent: too dark, or blurry (little sharp detail). Never blocks: it asks.
  function photoQuality(f) {
    return new Promise(function (resolve) {
      let url;
      try { url = URL.createObjectURL(f); } catch (e) { resolve(""); return; }
      const img = new Image();
      img.onload = function () {
        try {
          const W = 320, H = Math.max(1, Math.round(img.height * W / img.width));
          const c = document.createElement("canvas");
          c.width = W; c.height = H;
          const g = c.getContext("2d");
          g.drawImage(img, 0, 0, W, H);
          const d = g.getImageData(0, 0, W, H).data;
          const y = new Float32Array(W * H);
          let sum = 0;
          for (let i = 0, p = 0; i < d.length; i += 4, p++) { y[p] = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; sum += y[p]; }
          const mean = sum / (W * H);
          // how crisp the sharpest edges are: the 99.5th percentile of the Laplacian (low = blurry). It suits both a page
          // of text and a smooth passport photo, which a plain average would call blurry.
          const hist = new Uint32Array(1024);
          let n = 0;
          for (let r = 1; r < H - 1; r++) {
            for (let x = 1; x < W - 1; x++) {
              const p = r * W + x;
              hist[Math.min(1023, Math.round(Math.abs(y[p - W] + y[p + W] + y[p - 1] + y[p + 1] - 4 * y[p])))]++;
              n++;
            }
          }
          let left = n * 0.005, sharp = 1023;
          while (sharp > 0 && left > 0) { left -= hist[sharp]; if (left > 0) sharp--; }
          resolve(mean < 55 ? "dark" : sharp < BLUR_LIMIT ? "blurry" : "");
        } catch (e) { resolve(""); }
        URL.revokeObjectURL(url);
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(""); };
      img.src = url;
    });
  }
  const BLUR_LIMIT = 40;               // calibrated: sharp pages 160+, a sharp portrait ~70, blurred ones under 40
  function askRetake(inp, f, why) {
    retireOptions();
    note(tx(why));
    const wrap = el("div", "abc-options");
    wrap.setAttribute("role", "group");
    wrap.appendChild(optionButton(tx("retake"), "upload", function () { wrap.remove(); pick(inp); }));
    wrap.appendChild(optionButton(tx("anyway"), "", function () { wrap.remove(); upload(f); }));
    log.appendChild(wrap);
    scrollDown();
  }
  async function upload(f) {
    const card = el("span", "abc-filecard");
    card.appendChild(icon(IC.clip));
    card.appendChild(el("b", null, (pendingUpload && pendingUpload.label) || "File"));
    bubble("me", f.name, card);
    scrollDown();
    busy = true; sendBtn.disabled = true;
    retireOptions();
    setUpload(null);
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
  }
  fileIn.addEventListener("change", function () { sendFile(fileIn); });
  if (camIn) camIn.addEventListener("change", function () { sendFile(camIn); });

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

  // ---------------------------------------------------------------- the application form, as a sheet from the bottom
  const wrap = root.querySelector(".abc-sheet-wrap");
  const sheet = root.querySelector(".abc-sheet");
  const sBody = root.querySelector(".abc-sheet-body");
  const sTitle = root.querySelector(".abc-sheet-title");
  const sStep = root.querySelector(".abc-sheet-step");
  const sGo = root.querySelector(".abc-sheet-go");
  const sBack = root.querySelector(".abc-sheet-back");
  const sClose = root.querySelector(".abc-sheet-close");
  let pages = [], pageAt = 0, values = {}, errors = {}, tried = {}, opener = null;

  function check(f, raw) {                         // the server checks again; this only saves a round trip
    const v = String(raw || "").trim();
    const d = v.replace(/\D/g, "");
    if (!v) return f.required ? "This is needed." : "";
    if (f.choices && f.choices.length && f.type !== "choice" && f.choices.indexOf(v) < 0) return "Please pick one of the options.";
    if (f.type === "phone" && (d.length < 10 || d.length > 13)) return "Please write a phone number like 0300-1234567.";
    if (f.type === "cnic" && d.length !== 13) return "A CNIC or B-form number has 13 digits, like 35202-1234567-1.";
    if (f.type === "email" && !/^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(v)) return v.indexOf("@") < 0 ? "An email has an @ sign, like name@gmail.com." : "Please check the email's spelling.";
    if (f.type === "marks" && !/\d/.test(v)) return "Please write your marks like 870/1100 or 79%.";
    if (f.type === "number" && !/^\d+(\.\d+)?$/.test(v)) return "Please write a number.";
    if (v.length < 2) return "That seems a little short.";
    return "";
  }
  function buildPages(fields) {                     // a long list of choices gets its own page; other questions three to a page
    const out = [];
    let cur = null;
    fields.forEach(function (f) {
      if (f.choices && f.choices.length > 4) { out.push({ title: f.label, fields: [f] }); cur = null; return; }
      if (!cur || cur.fields.length >= 3) { cur = { title: out.length ? "More details" : "Your details", fields: [] }; out.push(cur); }
      cur.fields.push(f);
    });
    out.push({ title: "Check and send", review: true, fields: [] });
    return out;
  }
  function openSheet(at) {
    if (!currentForm) return;
    pages = buildPages(currentForm.fields);
    values = {}; errors = {}; tried = {};
    currentForm.fields.forEach(function (f) { values[f.key] = f.value || ""; if (f.error) { errors[f.key] = f.error; tried[f.key] = true; } });
    if (at < 0) {                                   // the server found something to fix: open where it is
      at = pages.findIndex(function (p) { return p.fields.some(function (f) { return errors[f.key]; }); });
      if (at < 0) at = 0;
    }
    opener = document.activeElement;
    wrap.hidden = false;
    root.classList.add("abc-sheet-open");
    draw(at);
  }
  // "More options": the rest of a long menu as a list from the bottom; one tap chooses
  const sFoot = root.querySelector(".abc-sheet-foot");
  function openList(rest) {
    opener = document.activeElement;
    sTitle.textContent = tx("more_title");
    sStep.textContent = "";
    sBack.hidden = true;
    sClose.hidden = false;
    sFoot.hidden = true;
    sheet.classList.add("is-list");
    sBody.textContent = "";
    rest.forEach(function (o) {
      let b;
      if (o.url) {
        b = el("a", "abc-listrow");
        b.href = o.url; b.target = "_blank"; b.rel = "noopener";
        b.addEventListener("click", closeSheet);
      } else {
        b = el("button", "abc-listrow");
        b.type = "button";
        b.addEventListener("click", function () { closeSheet(); choose(o.n, o.label); });
      }
      b.appendChild(el("span", null, o.label));
      b.appendChild(icon(IC.chev));
      sBody.appendChild(b);
    });
    wrap.hidden = false;
    root.classList.add("abc-sheet-open");
    const first = sBody.querySelector(".abc-listrow");
    if (first) first.focus({ preventScroll: true });
  }
  function closeSheet() {
    wrap.hidden = true;
    sFoot.hidden = false;
    sheet.classList.remove("is-list");
    root.classList.remove("abc-sheet-open");
    if (opener && opener.focus && document.contains(opener)) opener.focus();
  }
  function field(f) {
    const box = el("div", "abc-f");
    const id = "abc-f-" + f.key;
    if (f.choices && f.choices.length) {
      if (f.choices.length <= 4) box.appendChild(el("span", "abc-f-label abc-f-qlabel", f.label + (f.required ? "" : " (optional)")));
      const list = el("div", "abc-radios");
      list.setAttribute("role", "radiogroup");
      list.setAttribute("aria-label", f.label);
      f.choices.forEach(function (c) {
        const b = el("button", "abc-radio");
        b.type = "button";
        b.setAttribute("role", "radio");
        b.setAttribute("aria-checked", values[f.key] === c ? "true" : "false");
        b.appendChild(el("span", null, c));
        b.appendChild(el("i"));
        b.addEventListener("click", function () {
          values[f.key] = c; errors[f.key] = "";
          list.querySelectorAll(".abc-radio").forEach(function (r) { r.setAttribute("aria-checked", r === b ? "true" : "false"); });
          box.querySelector(".abc-f-err").textContent = "";
        });
        list.appendChild(b);
      });
      box.appendChild(list);
    } else {
      const wrapIn = el("label", "abc-f-box");
      wrapIn.setAttribute("for", id);
      wrapIn.appendChild(el("span", "abc-f-label", f.label + (f.required ? "" : " (optional)")));
      const inp = el("input", "abc-f-in");
      inp.id = id;
      inp.value = values[f.key] || "";
      const c = INPUTS[f.type];
      inp.setAttribute("inputmode", c ? c.mode : "text");
      inp.setAttribute("type", f.type === "email" ? "email" : f.type === "phone" ? "tel" : "text");
      inp.setAttribute("autocomplete", f.type === "email" ? "email" : f.type === "phone" ? "tel" : f.key === "name" ? "name" : "off");
      inp.placeholder = c && c.hint ? c.hint : "";
      inp.maxLength = c ? c.max : 200;
      inp.addEventListener("input", function () {
        const v = shape(inp.value, f.type);
        if (v !== inp.value) inp.value = v;
        values[f.key] = inp.value;
        if (tried[f.key]) paint(box, f);
        box.classList.toggle("is-filled", !!inp.value);
      });
      inp.addEventListener("blur", function () { if (inp.value) { tried[f.key] = true; paint(box, f); } });
      inp.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); go(); } });
      wrapIn.appendChild(inp);
      box.appendChild(wrapIn);
      box.classList.toggle("is-filled", !!inp.value);
    }
    const err = el("span", "abc-f-err");
    err.id = id + "-err";
    err.setAttribute("aria-live", "polite");
    box.appendChild(err);
    paint(box, f);
    return box;
  }
  function paint(box, f) {
    const e = tried[f.key] ? (check(f, values[f.key]) || errors[f.key] && values[f.key] === (f.value || "") && errors[f.key] || "") : "";
    box.classList.toggle("is-bad", !!e);
    box.querySelector(".abc-f-err").textContent = e;
    const inp = box.querySelector("input");
    if (inp) { inp.setAttribute("aria-invalid", e ? "true" : "false"); if (e) inp.setAttribute("aria-describedby", "abc-f-" + f.key + "-err"); else inp.removeAttribute("aria-describedby"); }
  }
  function draw(at) {
    pageAt = Math.max(0, Math.min(at, pages.length - 1));
    const p = pages[pageAt];
    sTitle.textContent = p.title;
    sStep.textContent = (pageAt + 1) + " of " + pages.length;
    const bar = sheet.querySelector(".abc-progress");
    bar.textContent = "";
    pages.forEach(function (_, i) { bar.appendChild(el("i", i <= pageAt ? "is-on" : "")); });
    sClose.setAttribute("aria-label", view === "cards" ? tx("later") : "Close the form (your answers are kept)");
    sClose.textContent = "";
    if (view === "cards") sClose.appendChild(el("span", null, tx("later")));
    else sClose.appendChild(icon(["M6 6l12 12M18 6 6 18"]));
    sBack.hidden = pageAt === 0;
    sClose.hidden = pageAt !== 0;
    sGo.textContent = p.review ? "Send" : "Continue";
    sBody.textContent = "";
    if (pageAt === 0) sBody.appendChild(el("p", "abc-sheet-intro", "Please fill in the student's details. Green means it's right; red tells you what to fix."));
    if (p.review) {
      sBody.appendChild(el("p", "abc-sheet-intro", "Please check. Tap a line to change it."));
      currentForm.fields.forEach(function (f) {
        const b = el("button", "abc-review");
        b.type = "button";
        const t = el("span");
        t.appendChild(el("small", null, f.label));
        t.appendChild(el("b", null, values[f.key] || "—"));
        b.appendChild(t);
        b.appendChild(icon(IC.chev));
        b.addEventListener("click", function () { draw(pages.findIndex(function (pg) { return pg.fields.indexOf(f) >= 0; })); });
        sBody.appendChild(b);
      });
    } else {
      p.fields.forEach(function (f) { sBody.appendChild(field(f)); });
    }
    sBody.scrollTop = 0;
    const first = sBody.querySelector(".is-bad input, .is-bad .abc-radio, input, .abc-radio, .abc-review");
    if (first) first.focus({ preventScroll: true });
  }
  function go() {
    const p = pages[pageAt];
    if (p.review) return submitForm();
    let bad = false;
    p.fields.forEach(function (f) { tried[f.key] = true; if (check(f, values[f.key])) bad = true; });
    if (bad) { draw(pageAt); return; }
    draw(pageAt + 1);
  }
  function submitForm() {
    for (let i = 0; i < pages.length; i++) {
      const bad = pages[i].fields.find(function (f) { return check(f, values[f.key]); });
      if (bad) { pages[i].fields.forEach(function (f) { tried[f.key] = true; }); draw(i); return; }
    }
    const out = {};
    currentForm.fields.forEach(function (f) { out[f.key] = String(values[f.key] || "").trim(); });
    const card = el("span", "abc-formcard");
    card.appendChild(icon(IC.form));
    const t = el("span");
    t.appendChild(el("b", null, currentForm.title || "Admission form"));
    t.appendChild(el("small", null, "Sent"));
    card.appendChild(t);
    const named = currentForm.fields.filter(function (f) { return out[f.key] && (f.key === "name" || f.type === "program"); })
      .map(function (f) { return out[f.key]; });
    closeSheet();
    bubble("me", named.join("\n") || "My answers", card);
    scrollDown();
    turn({ form: out });
  }
  sGo.addEventListener("click", go);
  sBack.addEventListener("click", function () { draw(pageAt - 1); });
  sClose.addEventListener("click", closeSheet);
  root.querySelector(".abc-scrim").addEventListener("click", closeSheet);
  sheet.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { e.stopPropagation(); closeSheet(); return; }
    if (e.key !== "Tab") return;                     // keep the keyboard inside the sheet while it is open
    const f = Array.prototype.filter.call(sheet.querySelectorAll("button, input"), function (n) { return !n.hidden && n.offsetParent !== null; });
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  });

  // ---------------------------------------------------------------- the ⋮ menu: chat style, start again
  const menuBtn = root.querySelector(".abc-menu-btn");
  const menu = root.querySelector(".abc-menu");
  function menuOpen(on) {
    menu.hidden = !on;
    menuBtn.setAttribute("aria-expanded", on ? "true" : "false");
    if (on) { const c = menu.querySelector("[aria-checked=true]") || menu.querySelector(".abc-menu-item"); if (c) c.focus(); }
  }
  menuBtn.addEventListener("click", function (e) { e.stopPropagation(); menuOpen(menu.hidden); });
  menu.addEventListener("keydown", function (e) {
    const items = Array.prototype.slice.call(menu.querySelectorAll(".abc-menu-item"));
    const i = items.indexOf(document.activeElement);
    if (e.key === "Escape") { e.stopPropagation(); menuOpen(false); menuBtn.focus(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
  });
  document.addEventListener("click", function (e) { if (!menu.hidden && !menu.contains(e.target)) menuOpen(false); });
  menu.querySelectorAll(".abc-menu-item[data-view]").forEach(function (b) {
    b.addEventListener("click", function () {
      setView(b.getAttribute("data-view"), true);
      setExpect(expect);
      menuOpen(false);
      menuBtn.focus();
    });
  });

  const waItem = root.querySelector(".abc-wa-item");
  if (waItem && WA) waItem.addEventListener("click", function () { menuOpen(false); window.open(waLink(), "_blank", "noopener"); });

  root.querySelector(".abc-restart").addEventListener("click", function () {
    menuOpen(false);
    if (busy) return;
    closeSheet();
    session = null;
    save(KEY, null);
    log.textContent = "";
    turn({});
  });

  applyLang();

  function start() {
    if (started) return;
    started = true;
    turn({});
  }

  // ---------------------------------------------------------------- opening and closing (sign-in page)
  // the round button's red "1" goes once the chat has been opened; the greeting bubble comes once per visit, after a few seconds
  const greet = root.querySelector(".abc-greet");
  const SEEN_KEY = "va-admission-chat:seen";
  function seen() { if (launcher) launcher.classList.add("is-seen"); save(SEEN_KEY, "1"); if (greet) greet.hidden = true; }
  if (launcher && load(SEEN_KEY)) launcher.classList.add("is-seen");
  if (greet) {
    let quiet = false;
    try { quiet = window.sessionStorage.getItem("va-admission-chat:greet") === "off"; } catch (e) { /* private mode */ }
    if (!quiet && !load(SEEN_KEY)) setTimeout(function () { if (panel.hidden) greet.hidden = false; }, 3000);
    greet.querySelector(".abc-greet-open").addEventListener("click", function () { open(); });
    greet.querySelector(".abc-greet-x").addEventListener("click", function () {
      greet.hidden = true;
      try { window.sessionStorage.setItem("va-admission-chat:greet", "off"); } catch (e) { /* private mode */ }
      if (launcher) launcher.focus();
    });
  }

  function open() {
    panel.hidden = false;
    root.classList.add("is-open");
    seen();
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
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape" && wrap.hidden && menu.hidden) close(); });
    if (/[?&]chat=1\b/.test(window.location.search)) open();
  }
})();
