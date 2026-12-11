"""Phone top bar (design 2B): one row -- title, portal, bell and More; the star, Tour, language switch and profile move
into More on phones only, and each item presses the original button (so they keep working exactly as before)."""
from pathlib import Path


def test_more_menu_on_phones_only():
    js = Path("static/js/admin-common.js").read_text()
    assert "function addMoreMenu(me)" in js and "addMoreMenu(me);" in js
    for original in ("star.click()", "tour.click()", "lang.click()", "out.click()"):
        assert original in js
    css = Path("static/css/dashboard.css").read_text()
    assert ".tb-more { display: none;" in css
    phone = css[css.rindex("@media (max-width: 699px) {\n  .tb-more { display: block; }"):]
    assert ".content-topbar #whoami { display: none !important; }" in phone
