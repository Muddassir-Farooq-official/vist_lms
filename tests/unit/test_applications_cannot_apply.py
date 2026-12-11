"""Applications: an account that cannot apply (e.g. the administrator opening an office's Applications page with their own
login) is told why, instead of an empty "What are you applying for?" list."""
from pathlib import Path


def test_the_page_says_why_nothing_can_be_applied_for():
    assert 'id="ap-cannot"' in Path("templates/_applications_portal.html").read_text()
    js = Path("static/js/applications-portal.js").read_text()
    assert "if (!r.ok || !types.length)" in js and "Applications are sent from a staff or student account." in js
    assert '$("ap-form").hidden = true;' in js
