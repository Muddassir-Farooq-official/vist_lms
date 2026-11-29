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
