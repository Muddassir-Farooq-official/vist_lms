// The training videos this person may watch (/api/v1/videos). Privacy-enhanced YouTube player (youtube-nocookie.com).
(function () {
  "use strict";
  const esc = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  fetch("/api/v1/videos", { credentials: "include" }).then(function (r) {
    if (r.status === 401) { location.href = "/?next=" + encodeURIComponent(location.pathname); return null; }
    return r.json();
  }).then(function (d) {
    if (!d) return;
    const list = document.getElementById("vp-list");
    list.innerHTML = (d.items || []).map(function (v) {
      return '<section class="vp-item"><h2>' + esc(v.title) + "</h2>" + (v.description ? '<p class="vp-desc">' + esc(v.description) + "</p>" : "") +
        '<div class="vp-frame"><iframe src="https://www.youtube-nocookie.com/embed/' + esc(v.youtube_id) + '?rel=0" title="' + esc(v.title) +
        '" loading="lazy" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe></div></section>';
    }).join("") || '<p class="vp-desc">No videos for you yet.</p>';
  });
})();
