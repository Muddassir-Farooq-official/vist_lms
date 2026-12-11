"""Regression (2.3.0): the "Given to you" menu section lacked the group badge every section has, and the menu code read
it without checking -- the whole page stopped starting (no bar, no portal switch, no bell, no data) for anyone with
pages given on Access control, and for an administrator viewing such a person."""
from pathlib import Path


def test_given_section_has_a_badge_and_the_menu_survives_a_section_without_one():
    js = Path("static/js/admin-common.js").read_text()
    given = js[js.index("function addGivenPages(me)"):js.index("function addGivenPages(me)") + 2500]
    assert 'badge.className = "drawer-group-badge";' in given
    assert 'if (!b || !sec.querySelector(".drawer-group")) return;' in js
    assert "if (!btn || !list) return;" in js
