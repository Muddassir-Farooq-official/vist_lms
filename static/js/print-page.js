/* Buttons on printable pages (reports, registers): print, and close the tab. Kept in a file because these pages allow no inline script. */
(function () {
  "use strict";
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-print]")) { window.print(); }
    if (e.target.closest("[data-close]")) { window.close(); }
  });
})();
