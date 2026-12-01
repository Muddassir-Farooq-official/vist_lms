// A small guided tour: dims the page, highlights one part at a time and explains it, with Back / Next / Skip.
//   VistTour.start([{ el: "#id", title: "…", text: "…", before: function () {…} }, …], { onEnd: fn })
// A step whose element is missing or hidden is skipped. Esc ends the tour; ← → move. On a phone the card sits at the bottom.
(function () {
  "use strict";
  let steps = [], i = 0, opts = {}, ring = null, card = null, keyHandler = null;
  const esc = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); };

  function visible(el) {
    if (!(el && el.getClientRects().length && getComputedStyle(el).visibility !== "hidden")) return false;
    const r = el.getBoundingClientRect();                       // a closed phone menu sits off the screen: skip it
    return r.right > 0 && r.left < window.innerWidth && r.width > 0;
  }
  const phone = function () { return window.innerWidth < 640; };

  function end() {
    if (ring) ring.remove();
    if (card) card.remove();
    ring = card = null;
    document.removeEventListener("keydown", keyHandler);
    window.removeEventListener("resize", place);
    window.removeEventListener("scroll", place, true);
    if (opts.onEnd) opts.onEnd();
  }

  function place() {
    if (!ring || !card) return;
    const s = steps[i], el = s && s.target;
    if (!el) return;
    const r = el.getBoundingClientRect(), pad = 6;
    ring.style.top = (r.top - pad) + "px";
    ring.style.left = (r.left - pad) + "px";
    ring.style.width = (r.width + pad * 2) + "px";
    ring.style.height = (r.height + pad * 2) + "px";
    if (phone()) {
      // the card goes to the half of the screen the highlighted part is NOT in, so it never covers it
      const low = r.top + r.height / 2 > window.innerHeight / 2;
      card.style.top = ""; card.style.left = "";
      card.classList.toggle("vt-top", low);
      card.classList.toggle("vt-bottom", !low);
      return;
    }
    card.classList.remove("vt-bottom", "vt-top");
    const cw = card.offsetWidth, ch = card.offsetHeight, gap = 14;
    let top = r.bottom + gap;
    if (top + ch > window.innerHeight - 8) top = Math.max(8, r.top - ch - gap);
    let left = Math.min(Math.max(8, r.left), window.innerWidth - cw - 8);
    card.style.top = top + "px";
    card.style.left = left + "px";
  }

  function show(n, dir) {
    if (n < 0) { n = 0; dir = 1; }
    if (n >= steps.length) { end(); return; }
    i = n;
    const s = steps[i];
    if (s.before) { try { s.before(); } catch (e) { /* keep going */ } }
    // give the page a moment to switch tabs or draw before measuring
    setTimeout(function () {
      const el = typeof s.el === "string" ? document.querySelector(s.el) : s.el;
      if (!visible(el)) { show(i + (dir || 1), dir || 1); return; }
      s.target = el;
      el.scrollIntoView({ block: phone() ? "nearest" : "center", behavior: "smooth" });
      let more = s.list || [];
      if (typeof s.more === "function") { try { more = more.concat(s.more() || []); } catch (e) { /* keep going */ } }
      card.innerHTML = '<div class="vt-count">' + (i + 1) + " / " + steps.length + '</div><h3 class="vt-title" id="vt-title">' + esc(s.title) + "</h3>" +
        '<p class="vt-text">' + esc(s.text) + "</p>" +
        (more.length ? '<ul class="vt-list">' + more.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>" : "") +
        (opts.onAutoChange ? '<label class="vt-auto"><input type="checkbox"' + (opts.auto ? " checked" : "") + "> Start tours by themselves on new pages</label>" : "") +
        '<div class="vt-actions"><button type="button" class="link-btn vt-skip">' + (i === steps.length - 1 ? "Close" : "Skip tour") + '</button><span class="vt-spacer"></span>' +
        (i > 0 ? '<button type="button" class="role-btn secondary-btn vt-back">Back</button>' : "") +
        '<button type="button" class="role-btn vt-next">' + (i === steps.length - 1 ? "Finish" : "Next") + "</button></div>";
      card.querySelector(".vt-skip").onclick = end;
      const auto = card.querySelector(".vt-auto input");
      if (auto) auto.onchange = function () { opts.auto = auto.checked; opts.onAutoChange(auto.checked); };
      card.querySelector(".vt-next").onclick = function () { show(i + 1, 1); };
      const back = card.querySelector(".vt-back");
      if (back) back.onclick = function () { show(i - 1, -1); };
      setTimeout(place, 260);
      place();
      card.querySelector(".vt-next").focus({ preventScroll: true });
    }, 120);
  }

  function start(list, options, waited) {
    // a message box open on the page (e.g. What's new) would sit on top of the tour: wait until it is closed
    if (document.querySelector("dialog[open]") && (waited || 0) < 120) {
      setTimeout(function () { start(list, options, (waited || 0) + 1); }, 500);
      return;
    }
    if (card) end();
    steps = list || [];
    opts = options || {};
    if (!steps.length) return;
    ring = document.createElement("div");
    ring.className = "vt-ring";
    card = document.createElement("div");
    card.className = "vt-card";
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-labelledby", "vt-title");
    document.body.appendChild(ring);
    document.body.appendChild(card);
    keyHandler = function (e) {
      if (e.key === "Escape") end();
      else if (e.key === "ArrowRight") show(i + 1, 1);
      else if (e.key === "ArrowLeft") show(i - 1, -1);
    };
    document.addEventListener("keydown", keyHandler);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    show(0, 1);
  }

  window.VistTour = { start: start, end: end };
})();
