/* Home pages, new design C (owner console → Designs → Home pages: New): a big tile for every page in this person's
   menu. The tiles are read from the menu itself, so they show exactly what the menu shows: the pages of this portal
   the person may open, and the pages given to them on Access control ("Given to you"), which the menu adds after the
   page loads. A red count comes from the menu's own counts (applications, tasks...) or from the page's key numbers
   (classes not marked, work to check). The tiles follow the menu as it changes. */
(function () {
  "use strict";
  var box = document.getElementById("home-tiles");
  var nav = document.querySelector("#drawer .drawer-nav");
  if (!box || !nav) return;

  var TONES = ["blue", "green", "amber", "violet", "pink", "teal"];
  var COUNTS = {                       // tile (menu slug) -> key number on this page that means "something waits"
    attendance: "k-unmarked", "my-class": "k-unmarked", assignments: "k-review", grading: "k-review",
    tasks: "k-tasks", applications: "k-req"
  };

  function number(id) {
    var el = document.getElementById(id);
    var n = el ? parseInt((el.textContent || "").replace(/[^0-9]/g, ""), 10) : NaN;
    return isNaN(n) ? 0 : n;
  }

  // Hidden on purpose (no right to it, trimmed, a section with nothing left): not a tile. A folded group is only
  // folded, so its pages still get tiles.
  function shut(a) {
    for (var el = a; el && el !== nav; el = el.parentElement) {
      if (el.hidden && !el.classList.contains("drawer-group-items")) return true;
    }
    return false;
  }

  function links() {
    var seen = {}, out = [];
    nav.querySelectorAll("a.drawer-link[data-nav]").forEach(function (a) {
      var slug = a.getAttribute("data-nav");
      var href = a.getAttribute("href") || "";
      if (slug === "home" || a.id === "back-to-admin" || seen[href] || shut(a)) return;
      seen[href] = true;
      var sec = a.closest(".drawer-section");
      out.push({ a: a, slug: slug, href: href, group: sec ? (sec.getAttribute("data-group") || "") : "" });
    });
    return out;
  }

  function tile(item, tone) {
    var a = document.createElement("a");
    a.className = "home-tile";
    a.href = item.href;
    a.setAttribute("data-tone", tone);
    a.setAttribute("data-nav", item.slug);
    var icon = document.createElement("span");
    icon.className = "home-tile-icon";
    var svg = item.a.querySelector("svg");
    if (svg) icon.appendChild(svg.cloneNode(true));
    var text = document.createElement("span");
    text.className = "home-tile-text";
    var name = document.createElement("b");
    var label = item.a.querySelector("span:not(.nav-badge)");
    name.textContent = (label ? label.textContent : item.a.textContent).trim();
    text.appendChild(name);
    if (item.group) {
      var g = document.createElement("small");
      g.textContent = item.group;
      text.appendChild(g);
    }
    a.appendChild(icon);
    a.appendChild(text);
    var badge = item.a.querySelector(".nav-badge");
    var n = badge ? parseInt(badge.textContent, 10) || 0 : 0;
    if (!n && COUNTS[item.slug]) n = number(COUNTS[item.slug]);
    if (n > 0) {
      var b = document.createElement("span");
      b.className = "home-tile-badge";
      b.textContent = n > 99 ? "99+" : String(n);
      a.appendChild(b);
      a.setAttribute("aria-label", name.textContent + ", " + b.textContent + " waiting");
    }
    return a;
  }

  function draw() {
    var groups = [], items = links();
    var frag = document.createDocumentFragment();
    items.forEach(function (it) {
      if (groups.indexOf(it.group) === -1) groups.push(it.group);
      frag.appendChild(tile(it, TONES[groups.indexOf(it.group) % TONES.length]));
    });
    box.replaceChildren(frag);
    box.hidden = items.length === 0;
  }

  var timer = null;
  function soon() { clearTimeout(timer); timer = setTimeout(draw, 120); }
  draw();
  new MutationObserver(soon).observe(nav, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"], characterData: true });
  var kpis = document.querySelector(".kpi-row");
  if (kpis) new MutationObserver(soon).observe(kpis, { childList: true, subtree: true, characterData: true });
})();
