"""Safe updates (scripts/deploy.sh, scripts/server/rollout.sh): an institute is moved to a tagged image only once it
passes its checks; one that fails is put back on its previous image by itself; a manual rollback; and the owner
console's requests are checked again on the server. Docker and curl are stand-ins that record what they were asked."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DOCKER = r'''#!/usr/bin/env bash
echo "LMS_IMAGE=${LMS_IMAGE:-} docker $*" >> "$T/docker.log"
if [ "$1" = compose ]; then
  case " $* " in
    *" ps -q app"*) echo cid1 ;;
    *" up -d "*) echo "${LMS_IMAGE:-latest}" > "$T/running" ;;
    *" run --rm migrate"*) [ "${FAIL_MIGRATE:-0}" = 1 ] && exit 1 ;;
  esac
  exit 0
fi
case "$1 $2" in
  "inspect -f") echo sha256:old ;;
  "image inspect")
    if [ "$3" = -f ]; then echo "${AHEAD_OK:-1}"; else case " ${MISSING:-} " in *" $3 "*) exit 1;; esac; fi ;;
  "run --rm") echo "oldhead (head)" ;;
esac
exit 0
'''

CURL = r'''#!/usr/bin/env bash
img="$(cat "$T/running" 2>/dev/null)"
url="${@: -1}"
bad=0; case " ${BAD:-} " in *" $img "*) bad=1;; esac
for a in "$@"; do
  if [ "$a" = '%{http_code}' ]; then
    if [ $bad = 1 ]; then echo 500; else case "$url" in */api/v1/auth/me) echo 401;; *) echo 200;; esac; fi
    exit 0
  fi
done
[ $bad = 1 ] && exit 22
echo '{"status":"ok"}'
'''


def _world(tmp_path: Path) -> tuple[Path, dict]:
    code = tmp_path / "code"
    (code / "scripts" / "server").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "deploy.sh", code / "scripts" / "deploy.sh")
    shutil.copy(ROOT / "scripts" / "server" / "rollout.sh", code / "scripts" / "server" / "rollout.sh")
    (code / ".env").write_text("APP_ENV=production\nDATABASE_URL=postgresql+asyncpg://u@h/vertexdb\nDATABASE_URL_SYNC=postgresql+psycopg://u@h/vertexdb\n")
    site = tmp_path / "sites" / "abc"
    site.mkdir(parents=True)
    (site / ".env").write_text("APP_ENV=production\nDATABASE_URL=postgresql+asyncpg://u@h/abcdb\nDATABASE_URL_SYNC=postgresql+psycopg://u@h/abcdb\n")
    (site / "compose.env").write_text(f"LMS_ENV_FILE={site}/.env\nLMS_PORT=8001\nLMS_IMAGE=vist-lms:v1\n")
    (site / "site.env").write_text("NAME=abc\nENABLED=1\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", DOCKER), ("curl", CURL), ("sleep", "#!/bin/sh\nexit 0\n"), ("chown", "#!/bin/sh\nexit 0\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "T": str(tmp_path), "LMS_SITES_DIR": str(tmp_path / "sites"),
           "LMS_ROLLOUT_DIR": str(tmp_path / "rollout"), "SKIP_BACKUP": "1", "LMS_HEALTH_TRIES": "2", "LMS_ROLLOUT_ANY_USER": "1"}
    return code, env


def _deploy(code, env, *args, **extra):
    return subprocess.run(["bash", str(code / "scripts" / "deploy.sh"), *args], env={**env, **extra}, capture_output=True, text=True)


def _kv(path: Path) -> dict:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def test_a_good_update_is_pinned_and_remembered(tmp_path):
    code, env = _world(tmp_path)
    r = _deploy(code, env, LMS_DEPLOY_IMAGE="vist-lms:v2")
    assert r.returncode == 0, r.stdout + r.stderr
    pins = _kv(code / ".env")
    assert pins["LMS_IMAGE"] == "vist-lms:v2" and pins["LMS_PREV_IMAGE"] == "vist-lms:base-vertex"   # untagged before: kept as base
    assert pins["APP_ENV"] == "production"                                                            # nothing else touched
    assert (tmp_path / "running").read_text().strip() == "vist-lms:v2"
    st = _kv(tmp_path / "rollout" / "sites" / "vertex.env")
    assert st["STATUS"] == "UPDATED" and st["IMAGE"] == "vist-lms:v2"
    log = (tmp_path / "docker.log").read_text()
    assert "LMS_IMAGE=vist-lms:v2 docker compose -f docker-compose.prod.yml --profile tools run --rm migrate" in log
    assert " build" not in log                                                                        # the tagged image is used as it is


def test_a_failing_update_is_put_back_by_itself_keeping_the_database(tmp_path):
    code, env = _world(tmp_path)
    r = _deploy(code, env, "--site", "abc", LMS_DEPLOY_IMAGE="vist-lms:v2", BAD="vist-lms:v2")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "ROLLED BACK [abc]" in r.stderr
    assert (tmp_path / "running").read_text().strip() == "vist-lms:v1"
    pins = _kv(tmp_path / "sites" / "abc" / "compose.env")
    assert pins["LMS_IMAGE"] == "vist-lms:v1" and "LMS_PREV_IMAGE" not in pins
    assert _kv(tmp_path / "rollout" / "sites" / "abc.env")["STATUS"] == "ROLLED_BACK"
    assert "downgrade" not in (tmp_path / "docker.log").read_text()                                    # v1 works on the newer database


def test_an_older_image_gets_its_database_stepped_back_first(tmp_path):
    code, env = _world(tmp_path)
    r = _deploy(code, env, "--site", "abc", LMS_DEPLOY_IMAGE="vist-lms:v2", BAD="vist-lms:v2", AHEAD_OK="0")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "LMS_IMAGE=vist-lms:v2 docker compose -p lms-abc" in (log := (tmp_path / "docker.log").read_text())
    assert "run --rm migrate alembic downgrade oldhead" in log


def test_a_failed_migration_changes_nothing(tmp_path):
    code, env = _world(tmp_path)
    r = _deploy(code, env, "--site", "abc", LMS_DEPLOY_IMAGE="vist-lms:v2", FAIL_MIGRATE="1")
    assert r.returncode == 1 and "Migration failed" in r.stderr
    assert not (tmp_path / "running").exists()                                                         # never restarted
    assert _kv(tmp_path / "sites" / "abc" / "compose.env")["LMS_IMAGE"] == "vist-lms:v1"
    assert _kv(tmp_path / "rollout" / "sites" / "abc.env")["STATUS"] == "FAILED"


def test_a_missing_image_is_refused(tmp_path):
    code, env = _world(tmp_path)
    r = _deploy(code, env, "--site", "abc", LMS_DEPLOY_IMAGE="vist-lms:v9", MISSING="vist-lms:v9")
    assert r.returncode == 1 and "is not on this server" in r.stderr


def test_rolling_back_by_hand(tmp_path):
    code, env = _world(tmp_path)
    assert _deploy(code, env, "--site", "abc", LMS_DEPLOY_IMAGE="vist-lms:v2").returncode == 0
    pins = _kv(tmp_path / "sites" / "abc" / "compose.env")
    assert pins["LMS_IMAGE"] == "vist-lms:v2" and pins["LMS_PREV_IMAGE"] == "vist-lms:v1"
    r = _deploy(code, env, "--site", "abc", "--rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "running").read_text().strip() == "vist-lms:v1"
    pins = _kv(tmp_path / "sites" / "abc" / "compose.env")
    assert pins["LMS_IMAGE"] == "vist-lms:v1" and pins["LMS_PREV_IMAGE"] == "vist-lms:v2"
    assert _kv(tmp_path / "rollout" / "sites" / "abc.env")["STATUS"] == "ROLLED_BACK"


def _rollout(code, env, *args):
    return subprocess.run(["bash", str(code / "scripts" / "server" / "rollout.sh"), *args], env=env, capture_output=True, text=True)


def test_console_requests_are_checked_again_and_holds_are_kept(tmp_path):
    code, env = _world(tmp_path)
    rdir = tmp_path / "rollout"
    assert _rollout(code, env, "prepare").returncode == 0
    req = rdir / "requests"
    (req / "1.req").write_text("ACTION=hold\nNAME=abc\nREASON=Exams until 15 Dec\n")
    (req / "2.req").write_text("ACTION=rollback\nNAME=../etc\n")                       # refused: not a name
    (req / "3.req").write_text("ACTION=approve\nIMAGE=vist-lms:v2\n")                  # nothing is waiting
    (req / "x;y.req").write_text("ACTION=release\nNAME=abc\n")                         # refused: bad id
    r = _rollout(code, env, "requests")
    assert r.returncode == 0, r.stderr
    assert _kv(rdir / "done" / "1.env")["RESULT"] == "OK"
    assert _kv(rdir / "holds" / "abc.env")["REASON"] == "Exams until 15 Dec"
    assert _kv(rdir / "done" / "2.env")["RESULT"] == "REFUSED"
    d3 = _kv(rdir / "done" / "3.env")
    assert d3["RESULT"] == "FAILED" and "No update is waiting" in d3["DETAIL"]
    assert not list(req.glob("*.req"))                                                 # every request is taken once
    st = _rollout(code, env, "status").stdout
    assert "ON HOLD: Exams until 15 Dec" in st and "vist-lms:v1" in st
    # an update while it is on hold is refused; after release it is allowed
    (rdir / "pending.env").write_text("IMAGE=vist-lms:v2\nSTAGE=WAITING\n")
    assert "on hold" in _rollout(code, env, "update", "abc").stderr
    assert _rollout(code, env, "release", "abc").returncode == 0 and not (rdir / "holds" / "abc.env").exists()
    # approving an older update than the one waiting is refused
    assert "newer update" in _rollout(code, env, "approve", "vist-lms:v1").stderr


def test_scripts_are_valid_bash():
    for f in ("scripts/deploy.sh", "scripts/deploy_all.sh", "scripts/server/rollout.sh", "scripts/server/sites.sh"):
        assert subprocess.run(["bash", "-n", str(ROOT / f)]).returncode == 0, f
