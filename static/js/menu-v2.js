/* New menu, design B (owner console → Designs → Menu: New). Loaded right after the side menu, only when it is on.
   Computers (900px and wider): the side menu becomes a slim rail of icons; a group's pages open beside it when its
   icon is clicked, and close on a click elsewhere, on Esc or on choosing a page.
   Phones: the bottom bar gets a big + in the middle with this portal's everyday jobs. A job is shown only when its
   page is in this person's menu, so nobody is offered a page they cannot open.
   The menu's own behaviour (counts, search, "Given to you", the phone drawer) is unchanged (admin-common.js). */
(function () {
  "use strict";
  var nav = document.querySelector('#drawer .drawer-nav[data-menu="v2"]');
  if (!nav) return;
  document.body.classList.add("menu-v2");
  var wide = window.matchMedia("(min-width: 900px)");
  var portal = location.pathname.split("/")[2] || "";

  // ------------------------------------------------------------------ computers: the icon rail
  function icons() {                         // a group shows its first page's icon (sections can arrive later)
    nav.querySelectorAll(".drawer-section > .drawer-group").forEach(function (btn) {
      if (btn.querySelector(".rail-icon")) return;
      var first = btn.parentElement.querySelector(".drawer-group-items svg");
      if (!first) return;
      var span = document.createElement("span");
      span.className = "rail-icon";
      span.setAttribute("aria-hidden", "true");
      span.appendChild(first.cloneNode(true));
      btn.insertBefore(span, btn.firstChild);
    });
  }
  function closeAll() {
    nav.querySelectorAll(".drawer-section.rail-open").forEach(function (s) {
      s.classList.remove("rail-open");
      var b = s.querySelector(".drawer-group");
      if (b) b.setAttribute("data-rail-open", "false");
    });
  }
  function open(sec) {
    var btn = sec.querySelector(".drawer-group"), list = sec.querySelector(".drawer-group-items");
    closeAll();
    sec.classList.add("rail-open");
    btn.setAttribute("data-rail-open", "true");
    var top = Math.max(8, Math.min(btn.getBoundingClientRect().top, window.innerHeight - 80));
    list.style.setProperty("--rail-top", top + "px");
    var firstLink = list.querySelector("a.drawer-link:not([hidden])");
    if (firstLink) firstLink.focus({ preventScroll: true });
  }
  // Runs before the menu's own fold/unfold (capture), and only on computers.
  nav.addEventListener("click", function (e) {
    if (!wide.matches) return;
    var btn = e.target.closest(".drawer-group");
    if (!btn || !nav.contains(btn)) return;
    e.stopPropagation();
    e.preventDefault();
    var sec = btn.parentElement;
    if (sec.classList.contains("rail-open")) closeAll(); else open(sec);
  }, true);
  document.addEventListener("click", function (e) {
    if (!e.target.closest || !e.target.closest(".drawer-section.rail-open")) closeAll();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    var openSec = nav.querySelector(".drawer-section.rail-open");
    if (!openSec) return;
    closeAll();
    var b = openSec.querySelector(".drawer-group");
    if (b) b.focus();
  });
  window.addEventListener("resize", function () { if (!wide.matches) closeAll(); });
  icons();
  new MutationObserver(icons).observe(nav, { childList: true, subtree: true });

  // The footer and the phone bar come after the menu in the page: wait for them.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", later); else later();

  function later() {
    // The rail is too narrow for words under the footer's icons: they become the buttons' names.
    document.querySelectorAll("#drawer .drawer-footer .drawer-link").forEach(function (a) {
      var t = (a.textContent || "").trim();
      if (t && !a.getAttribute("aria-label")) { a.setAttribute("title", t); }
    });

    // ------------------------------------------------------------------ phones: the + button
    var JOBS = {
      faculty: [["my-class", "Mark attendance"], ["attendance", "Mark attendance"], ["homework", "Add homework"], ["assignments", "Add an assignment"],
                ["exam-marks", "Enter marks"], ["grading", "Enter marks"], ["applications", "Apply for leave"]],
      staff: [["tasks", "My tasks"], ["applications", "Apply for leave"], ["purchases", "Ask to buy something"], ["complaints", "Report a problem"]],
      student: [["assignments", "Submit an assignment"], ["timetable", "Today's classes"], ["fees", "Pay fees"], ["applications", "Make a request"]],
      parent: [["fees", "Pay fees"], ["diary", "Today's diary"], ["marks", "Marks"], ["meetings", "Book a meeting"]],
      accounts: [["fees", "Collect fees"], ["fee-defaulters", "Fee defaulters"], ["approvals", "Approvals"], ["applications", "Apply for leave"]],
      library: [["issue-return", "Issue or return a book"], ["requests", "Book requests"], ["overdue", "Overdue books"], ["catalogue", "Find a book"]],
      admin: [["students", "Find a student"], ["attendance", "Attendance"], ["fees", "Fees"], ["approvals", "Approvals"]],
      principal: [["overview", "Overview"], ["staff-attendance", "Staff attendance"], ["attendance-checks", "Attendance checks"], ["reports", "Reports"]],
      hod: [["attendance", "Attendance"], ["progress", "Progress"], ["students", "Students"], ["reports", "Reports"]]
    };
    var SKIP = { home: 1, dashboard: 1, help: 1, profile: 1, account: 1, "my-warnings": 1 };

    function visible(a) {
      for (var el = a; el && el !== nav; el = el.parentElement) {
        if (el.hidden && !el.classList.contains("drawer-group-items")) return false;
      }
      return true;
    }
    function jobs() {
      var out = [], hrefs = {};
      function add(a, label) {
        var href = a.getAttribute("href");
        if (!href || hrefs[href] || out.length >= 4) return;
        hrefs[href] = true;
        var labelEl = a.querySelector("span:not(.nav-badge)");
        out.push({ a: a, href: href, label: label || (labelEl ? labelEl.textContent : a.textContent).trim() });
      }
      (JOBS[portal] || []).forEach(function (j) {
        var a = nav.querySelector('a.drawer-link[data-nav="' + j[0] + '"]');
        if (a && visible(a)) add(a, j[1]);
      });
      nav.querySelectorAll("a.drawer-link[data-nav]").forEach(function (a) {   // fill up with this person's own pages
        if (!SKIP[a.getAttribute("data-nav")] && visible(a) && a.id !== "back-to-admin") add(a, null);
      });
      return out;
    }

    var bar = document.querySelector(".bottom-nav");
    if (!bar) return;
    var more = document.getElementById("bottom-more");
    var links = Array.prototype.slice.call(bar.querySelectorAll("a.bottom-link"));
    links.forEach(function (a, i) { if (i > 2) a.classList.add("v2-spare"); });     // 2 pages, +, 1 page, More
    var plus = document.createElement("button");
    plus.type = "button";
    plus.className = "bottom-plus";
    plus.setAttribute("aria-label", "Everyday jobs");
    plus.setAttribute("aria-expanded", "false");
    plus.setAttribute("aria-controls", "quick-jobs");
    plus.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
    bar.insertBefore(plus, links[2] || more);

    var sheet = document.createElement("div");
    sheet.className = "quick-jobs";
    sheet.id = "quick-jobs";
    sheet.hidden = true;
    sheet.setAttribute("role", "dialog");
    sheet.setAttribute("aria-label", "Everyday jobs");
    document.body.appendChild(sheet);

    function fill() {
      sheet.replaceChildren();
      var list = jobs();
      list.forEach(function (j) {
        var a = document.createElement("a");
        a.className = "quick-job";
        a.href = j.href;
        var ic = j.a.querySelector("svg");
        var box = document.createElement("span");
        box.className = "quick-job-icon";
        if (ic) box.appendChild(ic.cloneNode(true));
        var t = document.createElement("span");
        t.textContent = j.label;
        a.appendChild(box);
        a.appendChild(t);
        sheet.appendChild(a);
      });
      plus.hidden = list.length === 0;
    }
    function show(on) {
      if (on) fill();
      sheet.hidden = !on;
      plus.setAttribute("aria-expanded", on ? "true" : "false");
      plus.classList.toggle("open", on);
      document.body.classList.toggle("quick-jobs-open", on);
      if (on) { var f = sheet.querySelector("a"); if (f) f.focus(); }
    }
    plus.addEventListener("click", function (e) { e.stopPropagation(); show(sheet.hidden); });
    document.addEventListener("click", function (e) { if (!sheet.hidden && !sheet.contains(e.target)) show(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !sheet.hidden) { show(false); plus.focus(); } });
  }
})();
