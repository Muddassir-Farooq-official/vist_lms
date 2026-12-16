/* The admissions chat on an institute's own website. Paste on the website:
     <script src="https://<portal>/static/js/admission-embed.js" async></script>
   Optional: data-label="..." (the greeting), data-colour="#00a884", data-side="left".
   It adds a round chat button in the corner, with a greeting bubble after a few seconds; the chat itself is the portal's public chat page in a frame
   (/admissions-chat?embed=1&src=website), so nothing on the website can read it and it needs no setup there. */
(function () {
  "use strict";
  if (window.__vaAdmissionChat) return;
  window.__vaAdmissionChat = true;
  const me = document.currentScript || document.querySelector('script[src*="admission-embed.js"]');
  if (!me) return;
  const origin = new URL(me.src).origin;
  const label = me.getAttribute("data-label") || "Admissions open! Questions? Chat with us.";
  const colour = /^#[0-9a-fA-F]{6}$/.test(me.getAttribute("data-colour") || "") ? me.getAttribute("data-colour") : "#00a884";
  const left = me.getAttribute("data-side") === "left";
  const side = left ? "left" : "right";
  const SVGNS = "http://www.w3.org/2000/svg";
  function svg(d, size, fill) {
    const s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", size); s.setAttribute("height", size); s.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", d);
    if (fill) p.setAttribute("fill", "currentColor");
    else { p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", "2.4"); p.setAttribute("stroke-linecap", "round"); }
    s.appendChild(p);
    return s;
  }

  // the round chat button, with a red "1" until the chat has been opened once
  const btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", label + " Open the admissions chat");
  btn.title = "Admissions chat";
  btn.style.cssText = "position:fixed;" + side + ":20px;bottom:20px;z-index:2147483000;width:60px;height:60px;padding:0;border:0;border-radius:50%;" +
    "display:grid;place-items:center;color:#fff;background:" + colour + ";box-shadow:0 6px 18px rgba(15,31,61,.3);cursor:pointer";
  btn.appendChild(svg("M12 2.2A9.8 9.8 0 0 0 3.6 17l-1.3 4.6a.5.5 0 0 0 .6.6l4.8-1.3A9.8 9.8 0 1 0 12 2.2Zm-4 8.6a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6Zm4 0a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6Zm4 0a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6Z", 32, true));
  const badge = document.createElement("span");
  badge.textContent = "1";
  badge.setAttribute("aria-hidden", "true");
  badge.style.cssText = "position:absolute;top:-2px;right:-2px;min-width:20px;height:20px;padding:0 5px;box-sizing:border-box;border-radius:10px;" +
    "border:2px solid #fff;background:#e11d48;color:#fff;font:700 11.5px/16px system-ui,sans-serif;text-align:center";
  function store(k, v) { try { if (v === undefined) return window.localStorage.getItem(k); window.localStorage.setItem(k, v); } catch (e) { /* private mode */ } return null; }
  if (!store("va-admission-embed:seen")) btn.appendChild(badge);

  // the greeting bubble above it, once per visit, after a few seconds
  const greet = document.createElement("div");
  greet.style.cssText = "position:fixed;" + side + ":20px;bottom:92px;z-index:2147483000;width:min(270px,calc(100vw - 40px));display:none;align-items:flex-start;" +
    "background:#fff;color:#111b21;border-radius:" + (left ? "14px 14px 14px 4px" : "14px 14px 4px 14px") + ";box-shadow:0 10px 30px rgba(15,31,61,.22);font:15px/1.35 system-ui,sans-serif";
  const gOpen = document.createElement("button");
  gOpen.type = "button";
  gOpen.textContent = label;
  gOpen.style.cssText = "flex:1;min-width:0;padding:12px 4px 12px 14px;border:0;background:transparent;color:inherit;font:inherit;text-align:left;cursor:pointer;border-radius:14px";
  const gX = document.createElement("button");
  gX.type = "button";
  gX.setAttribute("aria-label", "Hide this message");
  gX.style.cssText = "flex:none;width:36px;height:36px;margin:4px;border:0;border-radius:50%;background:transparent;color:#667781;cursor:pointer;display:grid;place-items:center";
  gX.appendChild(svg("M6 6l12 12M18 6 6 18", 16, false));
  greet.appendChild(gOpen); greet.appendChild(gX);
  let quiet = false;
  try { quiet = window.sessionStorage.getItem("va-admission-embed:greet") === "off"; } catch (e) { /* private mode */ }
  gX.addEventListener("click", function () {
    greet.style.display = "none";
    try { window.sessionStorage.setItem("va-admission-embed:greet", "off"); } catch (e) { /* private mode */ }
    btn.focus();
  });
  gOpen.addEventListener("click", function () { show(true); });
  const frame = document.createElement("iframe");
  frame.title = "Admissions chat";
  frame.src = origin + "/admissions-chat?embed=1&src=website";
  frame.setAttribute("allow", "clipboard-write");
  frame.loading = "lazy";
  function place() {
    const phone = window.matchMedia("(max-width: 600px)").matches;
    frame.style.cssText = "position:fixed;z-index:2147483001;border:0;background:transparent;display:none;" +
      (phone ? "inset:0;width:100%;height:100%;border-radius:0" : side + ":18px;bottom:18px;width:400px;height:min(660px,calc(100vh - 36px));border-radius:18px;box-shadow:0 24px 60px rgba(15,31,61,.32)");
  }
  place();
  let open = false;
  function show(on) {
    open = on;
    frame.style.display = on ? "block" : "none";
    btn.style.display = on ? "none" : "grid";
    greet.style.display = "none";
    if (on) { store("va-admission-embed:seen", "1"); if (badge.parentNode) badge.remove(); }
  }
  btn.addEventListener("click", function () { show(true); });
  window.addEventListener("message", function (e) {
    if (e.origin === origin && e.data && e.data.abc === "close") show(false);
  });
  window.addEventListener("resize", function () { const was = open; place(); show(was); });
  function add() {
    document.body.appendChild(frame); document.body.appendChild(greet); document.body.appendChild(btn);
    if (!quiet && !store("va-admission-embed:seen")) setTimeout(function () { if (!open) greet.style.display = "flex"; }, 3000);
  }
  if (document.body) add(); else document.addEventListener("DOMContentLoaded", add);
})();
