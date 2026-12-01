"""After a deploy the owner console restarts by itself (sites.sh jobs, every minute, as root) once its image is not the
newest, or when it is not running; never more than once every 10 minutes."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(tmp_path, latest: str, running: str, stamp_age: int | None = None) -> str:
    text = (ROOT / "scripts" / "server" / "sites.sh").read_text()
    fn = text[text.index("console_if_stale() {"):text.index("# Safe updates:", text.index("console_if_stale() {"))]
    (tmp_path / "console").mkdir(exist_ok=True)
    (tmp_path / "console" / "console.env").write_text("X=1\n")
    stamp = Path("/tmp/lms-console-restart.stamp")
    stamp.unlink(missing_ok=True)
    if stamp_age is not None:
        stamp.touch()
        subprocess.run(["touch", "-d", f"-{stamp_age} seconds", str(stamp)], check=True)
    script = f'''
CONSOLE_DIR={tmp_path}/console
docker() {{ case "$1 $2" in "image inspect") echo "{latest}";; "inspect -f") echo "{running}";; esac; }}
console_compose() {{ echo "fake_compose"; }}
fake_compose() {{ [ -n "{running}" ] && echo cid1; }}
console_restart() {{ echo RESTARTED; }}
{fn}
console_if_stale
'''
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
    stamp.unlink(missing_ok=True)
    return out


def test_restarts_only_when_the_console_is_behind(tmp_path):
    assert "restarted with the newest version" in _run(tmp_path, "sha:new", "sha:old")
    assert _run(tmp_path, "sha:new", "sha:new") == ""                    # already the newest: nothing
    assert "restarted" in _run(tmp_path, "sha:new", "")                  # not running at all: started again
    assert _run(tmp_path, "sha:new", "sha:old", stamp_age=60) == ""      # tried a minute ago: wait
    assert "restarted" in _run(tmp_path, "sha:new", "sha:old", stamp_age=900)


def test_the_server_lists_its_portals_without_secrets(tmp_path):
    text = (ROOT / "scripts" / "server" / "sites.sh").read_text()
    helpers = text[text.index("envget() {"):text.index("\n}\n", text.index("envget() {")) + 3]
    fn = text[text.index("portals_list() {"):text.index("\n}\n", text.index("portals_list() {")) + 3]
    code, sites, rdir = tmp_path / "code", tmp_path / "sites", tmp_path / "rollout"
    for p in (code, sites / "fims", sites / "demovist", rdir):
        p.mkdir(parents=True)
    (code / ".env").write_text('INSTITUTE_NAME="VIST Abbottabad"\nCONSOLE_TOKEN=secretsecret\n')
    (sites / "fims" / "site.env").write_text('NAME=fims\nTITLE="FIMS Haripur"\nDOMAIN=fims.example\nENABLED=1\n')
    (sites / "fims" / "compose.env").write_text("LMS_PORT=8001\n")
    (sites / "demovist" / "site.env").write_text('NAME=demovist\nTITLE="Demo"\nDOMAIN=demo.example\nENABLED=0\nDEMO=1\n')
    (sites / "demovist" / "compose.env").write_text("LMS_PORT=8002\n")
    r = subprocess.run(["bash", "-c", f"CODE_DIR={code}; SITES_DIR={sites}; LMS_ROLLOUT_DIR={rdir}\n{helpers}\n{fn}\nportals_list"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = [line.split("\t") for line in (rdir / "portals.txt").read_text().splitlines()]
    assert rows[0][:4] == ["vertex", "VIST Abbottabad", "", "8000"]
    assert ["demovist", "Demo", "demo.example", "8002", "0", "1"] in rows and ["fims", "FIMS Haripur", "fims.example", "8001", "1", "0"] in rows
    assert "secret" not in (rdir / "portals.txt").read_text()
