"""Someone with two portals (e.g. Teacher + Principal) can switch on a phone too: the top-bar box shrank to a bare arrow
there, so the same choice is also at the top of the side menu, with its name (admin-common.js addPortalSwitcher)."""
from pathlib import Path


def test_the_switch_is_in_the_side_menu_on_phones():
    js = Path("static/js/admin-common.js").read_text()
    assert 'copy.id = "portal-switch-menu"' in js and 'cap.textContent = "Switch portal"' in js
    css = Path("static/css/dashboard.css").read_text()
    phone = css[css.rindex("@media (max-width: 699px) {\n  #portal-switch { display: none; }"):]
    assert ".drawer-portal-switch { display: block; }" in phone
    assert ".drawer-portal-switch { display: none;" in css
