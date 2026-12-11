/* Sign-in page, new design (owner console → Designs → Sign-in page: New).
   "I am: Student / Parent / Staff" only changes what the username box asks for: its label, an example, the phone
   keyboard and a hint. The server accepts any username exactly as before. A parent's username is the guardian's CNIC
   as 13 digits, so dashes and spaces typed there are taken out. The last choice is remembered on this device. */
(function () {
  "use strict";
  var box = document.getElementById("signin-who");
  if (!box) return;
  var input = document.getElementById("username");
  var label = document.getElementById("username-label");
  var hint = document.getElementById("username-hint");
  var submit = document.getElementById("submit-label");
  var KEY = "vist_signin_who";
  var KINDS = {
    student: { label: "Roll number", example: "e.g. 26001", mode: "text", hint: "It is on your ID card and fee challan.", as: "Sign in as a student" },
    parent: { label: "Your CNIC", example: "13 digits, e.g. 3520212345671", mode: "numeric", hint: "The CNIC of the guardian the institute has on record.", as: "Sign in as a parent" },
    staff: { label: "Employee code", example: "e.g. EMP-0001", mode: "text", hint: "Teachers and office staff: the code the office gave you.", as: "Sign in as staff" }
  };
  var current = "student";

  function apply(kind) {
    var k = KINDS[kind] || KINDS.student;
    current = KINDS[kind] ? kind : "student";
    label.textContent = k.label;
    input.setAttribute("placeholder", k.example);
    input.setAttribute("inputmode", k.mode);
    if (hint) hint.textContent = k.hint;
    submit.setAttribute("data-idle", k.as);
    if (!document.getElementById("submit-btn").disabled) submit.textContent = k.as;
    if (current === "parent") digitsOnly();
  }
  function digitsOnly() {
    var v = input.value, d = v.replace(/[\s-]/g, "");
    if (d !== v && /^\d*$/.test(d)) input.value = d;
  }

  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { saved = null; }
  if (saved && KINDS[saved]) {
    var r = box.querySelector('input[value="' + saved + '"]');
    if (r) r.checked = true;
  }
  apply((box.querySelector("input:checked") || {}).value);

  box.addEventListener("change", function (e) {
    if (!e.target || e.target.name !== "who") return;
    apply(e.target.value);
    try { localStorage.setItem(KEY, current); } catch (err) { /* private mode: just not remembered */ }
    input.focus();
  });
  input.addEventListener("input", function () { if (current === "parent") digitsOnly(); });
})();
