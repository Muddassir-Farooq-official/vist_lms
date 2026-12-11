// CI (job "Page scripts"): every page script must use only names it defines or the browser has. A missing one (e.g.
// "VA is not defined") stops that page completely in people's browsers; this catches it before it is deployed.
// Shared objects the pages set up for each other (window.X = ...) are listed as globals.
import globals from "globals";
export default [{
  files: ["**/*.js"],
  languageOptions: { ecmaVersion: 2022, sourceType: "script",
    globals: { ...globals.browser, Charts: "readonly", VistAdmin: "readonly", Dash: "readonly", AttendanceUI: "readonly" } },
  rules: { "no-undef": "error" },
}];
