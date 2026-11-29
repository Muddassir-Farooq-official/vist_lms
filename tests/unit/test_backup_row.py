"""The row a backup writes for the Backups page (and the owner console) must survive an institute with many uploaded
files: the backup account's listing used to be passed in an environment variable, which Linux refuses past ~128 KB
("Argument list too long"), so Vertex's nightly backups were never shown although they ran."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_a_huge_listing_still_writes_the_row(tmp_path):
    text = (ROOT / "scripts" / "server" / "backup.sh").read_text()
    start = text.index('KIND="${BACKUP_KIND:-NIGHTLY}"')
    end = text.index("export KIND STARTED")
    files = [{"Path": f"files/current/u/{i:06d}-a-fairly-long-upload-name.pdf", "Size": 1000, "ModTime": "2026-11-29T00:00:00Z"} for i in range(6000)]
    files += [{"Path": "daily/vist-db-20261129-2130.dump", "Size": 7000000, "ModTime": "2026-11-29T21:30:00Z"}]
    (tmp_path / "listing.json").write_text(json.dumps(files))
    assert len(json.dumps(files)) > 400_000                                     # far past what one variable may hold
    script = f'''
set -u
say() {{ echo "SAY: $*"; }}
rclone() {{ cat {tmp_path}/listing.json; }}
psql_run() {{ cat > {tmp_path}/sql.txt; }}
REMOTE=lmsbk-vertex:
cd {tmp_path}
{text[start:end]}
run_row true "Backup OK"
ls /tmp/tmp.* 2>/dev/null | wc -l > {tmp_path}/left.txt
'''
    before = len(list(Path("/tmp").glob("tmp.*")))
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Argument list too long" not in r.stderr and "SAY:" not in r.stdout, r.stdout + r.stderr
    sql = (tmp_path / "sql.txt").read_text()
    assert sql.startswith("INSERT INTO backup_runs") and "$v$Backup OK$v$" in sql
    assert ", 6001, " in sql and "vist-db-20261129-2130.dump" in sql            # objects counted, the copy listed
    assert int((tmp_path / "left.txt").read_text()) <= before                    # the temporary file is removed
