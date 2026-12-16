/* The admissions chat on an institute's own website. Paste on the website:
     <script src="https://<portal>/static/js/admission-embed.js" async></script>
   It adds a chat button in the corner; the chat itself is the portal's public chat page in a frame
   (/admissions-chat?embed=1&src=website), so nothing on the website can read it and it needs no setup there. */
(function () {
  "use strict";
  if (window.__vaAdmissionChat) return;
  window.__vaAdmissionChat = true;
  const me = document.currentScript || document.querySelector('script[src*="admission-embed.js"]');
  if (!me) return;
  const origin = new URL(me.src).origin;
  const label = me.getAttribute("data-label") || "Admissions open: chat with us";
  const colour = /^#[0-9a-fA-F]{6}$/.test(me.getAttribute("data-colour") || "") ? me.getAttribute("data-colour") : "#1d4ed8";

  const btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", label);
  btn.textContent = "💬  " + label;
  btn.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:2147483000;border:0;border-radius:999px;padding:13px 18px;font:600 15px system-ui,sans-serif;" +
    "color:#fff;background:" + colour + ";box-shadow:0 10px 30px rgba(15,31,61,.3);cursor:pointer;max-width:calc(100vw - 36px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
  const frame = document.createElement("iframe");
  frame.title = "Admissions chat";
  frame.src = origin + "/admissions-chat?embed=1&src=website";
  frame.setAttribute("allow", "clipboard-write");
  frame.loading = "lazy";
  function place() {
    const phone = window.matchMedia("(max-width: 600px)").matches;
    frame.style.cssText = "position:fixed;z-index:2147483001;border:0;background:transparent;display:none;" +
      (phone ? "inset:0;width:100%;height:100%;border-radius:0" : "right:18px;bottom:18px;width:400px;height:min(660px,calc(100vh - 36px));border-radius:18px;box-shadow:0 24px 60px rgba(15,31,61,.32)");
  }
  place();
  let open = false;
  function show(on) { open = on; frame.style.display = on ? "block" : "none"; btn.style.display = on ? "none" : "block"; }
  btn.addEventListener("click", function () { show(true); });
  window.addEventListener("message", function (e) {
    if (e.origin === origin && e.data && e.data.abc === "close") show(false);
  });
  window.addEventListener("resize", function () { const was = open; place(); show(was); });
  function add() { document.body.appendChild(frame); document.body.appendChild(btn); }
  if (document.body) add(); else document.addEventListener("DOMContentLoaded", add);
})();
