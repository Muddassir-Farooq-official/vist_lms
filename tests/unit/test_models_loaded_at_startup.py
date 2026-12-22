"""Every table the running app links to is loaded when the app starts, not only when its page is first opened.

The test suite imports every model up front (tests/conftest.py), so a model that the app itself loads late still passes
there. This starts a fresh Python, imports app.main the way the server does, and resolves every foreign key. In 2.4.10
activities.committee_id could not find "committees" until someone opened a committees page, and every student
record failed to open ("Could not open this record") after each restart.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = """
import app.main
from app.core.database import Base
bad = []
for table in Base.metadata.tables.values():
    for fk in table.foreign_keys:
        try:
            fk.column
        except Exception:
            bad.append(f"{table.name}.{fk.parent.name} -> {fk.target_fullname}")
print("UNRESOLVED:" + ",".join(bad))
"""


def test_every_foreign_key_resolves_in_a_freshly_started_app():
    out = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=180)
    line = [x for x in out.stdout.splitlines() if x.startswith("UNRESOLVED:")]
    assert line, out.stderr[-2000:]
    assert line[0] == "UNRESOLVED:", f"tables the app does not load at startup: {line[0][11:]}"


def test_the_enrollment_removal_check_matches_links_by_name():
    src = (ROOT / "app/academics/service.py").read_text()
    assert 'fk.target_fullname == "enrollments.id"' in src
    assert "fk.column.table.name" not in src
