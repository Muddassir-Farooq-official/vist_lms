"""The demo's sample data signs in through the app itself. On a real server COOKIE_SECURE=true, and a secure sign-in
cookie is never sent back over plain http: every demo stopped right after signing in. It must use https."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_demo_seed_signs_in_over_https():
    text = (ROOT / "scripts" / "seed_demo_data.py").read_text()
    assert 'DEMO_URL = "https://demo"' in text
    assert 'base_url="http://' not in text and text.count("base_url=DEMO_URL") == 3
