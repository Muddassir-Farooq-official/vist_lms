"""Found by the whole-app page audit (every page, eight kinds of people, View as, phone): pages that stopped in the
browser. The CI job "Page scripts" (scripts/eslint.config.mjs) now catches any undefined name before a deploy."""
from pathlib import Path


def test_videos_and_support_set_up_the_shared_helper():
    for f in ("static/js/videos-admin.js", "static/js/support.js"):
        assert "const VA = window.VistAdmin;" in Path(f).read_text(), f


def test_record_leave_lists_the_staff_from_the_board():
    js = Path("static/js/staff-leave.js").read_text()
    assert "(r.body && r.body.people) || []" in js and "staff.map(" in js and "r.body.map(" not in js


def test_help_opens_for_someone_given_administration_pages():
    assert "/^\\/dashboard\\/admin\\/help\\/?$/.test(window.location.pathname)" in Path("static/js/admin-common.js").read_text()


def test_ci_checks_page_scripts_before_deploying():
    wf = Path(".github/workflows/ci-cd.yml").read_text()
    assert "page-scripts:" in wf and "needs: [migrations, test, lint, secrets, page-scripts]" in wf
    assert '"no-undef": "error"' in Path("scripts/eslint.config.mjs").read_text()
