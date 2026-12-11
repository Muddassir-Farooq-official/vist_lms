"""Switch portal (design A): a labelled button in the top bar that opens the list of the person's portals -- under the
button on wide screens, as a sheet from the bottom on phones (the old box shrank to a bare arrow there)."""
from pathlib import Path


def test_the_switch_is_a_labelled_button_with_a_menu_and_a_phone_sheet():
    js = Path("static/js/admin-common.js").read_text()
    assert 'id="portal-switch" class="ps-btn" aria-haspopup="true"' in js and 'role="menu" aria-label="Switch portal"' in js
    assert '"CLINICAL_SUPERVISOR", "Clinical", "/dashboard/clinical"' in js           # was missing from the list
    assert 'e.key === "Escape"' in js and 'e.key === "ArrowDown"' in js                 # keyboard
    css = Path("static/css/dashboard.css").read_text()
    phone = css[css.rindex("@media (max-width: 699px) {\n  .ps-btn"):]
    assert ".ps-menu { z-index: 9999; position: fixed;" in phone and ".ps-short { display: inline; }" in phone
