"""A page someone may not open (design 3B): a card saying whose page it is and who is signed in, with the way home,
signing in as someone else and -- for staff on a page of the administration -- a request to an administrator."""
from pathlib import Path


def test_no_access_is_a_card_with_a_way_forward():
    js = Path("static/js/admin-common.js").read_text()
    assert "function noAccessCard(gate, me)" in js and "if (authGate) noAccessCard(authGate, me.body);" in js
    assert 'href="/">Go to my home</a>' in js and 'href="/?reauth=1">Sign in as someone else</a>' in js
    assert 'offerToAsk(gate.querySelector(".na-ask"), me);' in js and '"/api/v1/access/ask"' in js
    assert "does not have access to this area" not in js                                # the old grey line is gone
    assert ".na-card {" in Path("static/css/dashboard.css").read_text()
