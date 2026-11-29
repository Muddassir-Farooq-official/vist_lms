#!/usr/bin/env bash
# Runs ON THE VPS (through scripts/deploy_all.sh or scripts/server/rollout.sh). Updates ONE institute to one image.
# Order: safety checks -> backup real DB -> migrate -> seed -> restart -> health and smoke checks.
#   * Fails before the restart: the old app keeps running, nothing else changed (each migration is transactional).
#   * Fails after the restart (does not start, or the sign-in page / API / static files do not answer): it is put back
#     on the image it ran before, by itself, within a minute (exit 3, "ROLLED BACK"). The database is kept: migrations
#     only ever add, and every image from 1.78 on works on a database a newer version migrated (LABEL lms.ahead_ok,
#     app/core/migration_guard.py). An older image without that label gets the database stepped back to its own
#     revision first.
#
#   bash scripts/deploy.sh [--site <name>]                     Vertex (/opt/vist-lms, port 8000) or another institute
#   LMS_DEPLOY_IMAGE=vist-lms:<tag> bash scripts/deploy.sh ... to that image (made by scripts/server/rollout.sh build);
#                                                              without it Vertex builds the image from the code here
#   bash scripts/deploy.sh [--site <name>] --rollback          back to the image it ran before (LMS_PREV_IMAGE)
#
# Which image each institute runs is kept in LMS_IMAGE (its compose.env; Vertex: /opt/vist-lms/.env), so every
# "docker compose up" anywhere keeps that version. LMS_PREV_IMAGE is the one before it.
set -euo pipefail
cd "$(dirname "$0")/.."
CODE_DIR="$PWD"
SITES_DIR="${LMS_SITES_DIR:-/opt/lms-sites}"
ROLLOUT_DIR="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}"

SITE=""; ROLLBACK=0
while [ $# -gt 0 ]; do
  case "$1" in
    --site) SITE="${2:-}"; shift 2 || true
            printf '%s' "$SITE" | grep -Eq '^[a-z][a-z0-9]{1,19}$' || { echo "Use: bash scripts/deploy.sh --site <name>" >&2; exit 2; } ;;
    --rollback) ROLLBACK=1; shift ;;
    *) echo "Use: bash scripts/deploy.sh [--site <name>] [--rollback]" >&2; exit 2 ;;
  esac
done
NAME="${SITE:-vertex}"

log() { printf '\n\033[1;34m==> %s%s\033[0m\n' "${SITE:+[$SITE] }" "$*"; }
die() { printf '\n\033[1;31mDEPLOY FAILED%s: %s\033[0m\n' "${SITE:+ [$SITE]}" "$*" >&2; record FAILED "$*"; exit 1; }

if [ -z "$SITE" ]; then
  COMPOSE="docker compose -f docker-compose.prod.yml"
  ENV_FILE=".env"
  PIN_FILE="$CODE_DIR/.env"
  WORK_DIR="$CODE_DIR"
  PORT=8000
else
  WORK_DIR="$SITES_DIR/$SITE"
  [ -f "$WORK_DIR/compose.env" ] || { echo "$WORK_DIR/compose.env is missing (add the institute with scripts/server/sites.sh add)" >&2; exit 1; }
  COMPOSE="docker compose -p lms-$SITE -f $CODE_DIR/docker-compose.prod.yml --env-file $WORK_DIR/compose.env"
  ENV_FILE="$WORK_DIR/.env"
  PIN_FILE="$WORK_DIR/compose.env"
  PORT="$(grep -E '^LMS_PORT=' "$WORK_DIR/compose.env" | cut -d= -f2)"
  [ -n "$PORT" ] || { echo "LMS_PORT is missing in $WORK_DIR/compose.env" >&2; exit 1; }
fi
envval() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | sed -e 's/^["'\'']//' -e 's/["'\'']$//'; }
pinval() { [ -f "$PIN_FILE" ] && grep -E "^$1=" "$PIN_FILE" | tail -1 | cut -d= -f2- | sed -e 's/^["'\'']//' -e 's/["'\'']$//' || true; }
setpin() {   # setpin KEY VALUE: change one line of the pin file in place (never rewrites anything else in it)
  local k="$1" v="$2" tmp
  [ -f "$PIN_FILE" ] || return 0
  tmp="$(mktemp "$PIN_FILE.XXXX")"
  grep -vE "^$k=" "$PIN_FILE" > "$tmp" || true
  [ -n "$v" ] && printf '%s=%s\n' "$k" "$v" >> "$tmp"
  chmod --reference="$PIN_FILE" "$tmp" 2>/dev/null || true
  chown --reference="$PIN_FILE" "$tmp" 2>/dev/null || true
  mv -f "$tmp" "$PIN_FILE"
}
# What happened, for the owner console's Updates page (scripts/server/rollout.sh status). Never fails the deploy.
record() {
  local status="$1" detail="${2:-}" f
  { mkdir -p "$ROLLOUT_DIR/sites" && f="$ROLLOUT_DIR/sites/$NAME.env" && {
      printf 'NAME=%s\nSTATUS=%s\nAT=%s\nIMAGE=%s\nPREV_IMAGE=%s\nTRIED=%s\nDETAIL=%s\n' "$NAME" "$status" "$(date -u +%FT%TZ)" \
        "$(pinval LMS_IMAGE)" "$(pinval LMS_PREV_IMAGE)" "${NEW_IMAGE:-}" "$(printf '%s' "$detail" | tr '\n\t' '  ' | cut -c1-300)"
    } > "$f.tmp" && mv -f "$f.tmp" "$f" && chmod 644 "$f"
    printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$NAME" "$status" "${NEW_IMAGE:-}" "$(printf '%s' "$detail" | tr '\n\t' '  ' | cut -c1-300)" >> "$ROLLOUT_DIR/log"
  } 2>/dev/null || true
}

compose_up() {   # compose_up IMAGE: start this institute on that image
  LMS_IMAGE="$1" $COMPOSE up -d --no-build --remove-orphans
}

healthy() {      # the app answers ready, and the pages people use answer as they should
  local i code
  for i in $(seq 1 "${LMS_HEALTH_TRIES:-30}"); do
    if curl -fsS "http://127.0.0.1:$PORT/health/ready" >/dev/null 2>&1; then
      echo "Ready after ~$((i*2))s"
      code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/")"
      [ "$code" = 200 ] || { echo "The sign-in page answered $code (expected 200)"; return 1; }
      code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/v1/auth/me")"
      [ "$code" = 401 ] || { echo "The API answered $code to a signed-out request (expected 401)"; return 1; }
      code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/static/css/theme.css")"
      [ "$code" = 200 ] || { echo "The style sheet answered $code (expected 200)"; return 1; }
      return 0
    fi
    sleep 2
  done
  echo "Not ready within 60s"
  return 1
}

# The image running now, kept under a tag so it can always be gone back to (an institute deployed before images were
# tagged runs an untagged "latest": it gets vist-lms:base-<name>).
current_image() {
  local pinned cid id
  pinned="$(pinval LMS_IMAGE)"
  if [ -n "$pinned" ] && docker image inspect "$pinned" >/dev/null 2>&1; then echo "$pinned"; return; fi
  cid="$($COMPOSE ps -q app 2>/dev/null | head -1)"
  [ -n "$cid" ] || return 0
  id="$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null)" || return 0
  docker tag "$id" "vist-lms:base-$NAME" && echo "vist-lms:base-$NAME" || true
}

# Put this institute back on TARGET (it was on FROM). Leaves the database as it is when TARGET can work on a newer
# database; otherwise steps the database back to TARGET's revision with FROM's migrations first.
rollback_to() {
  local target="$1" from="$2" ok_ahead old_head
  ok_ahead="$(docker image inspect -f '{{index .Config.Labels "lms.ahead_ok"}}' "$target" 2>/dev/null || true)"
  if [ "$ok_ahead" != "1" ] && [ -n "$from" ]; then
    old_head="$(docker run --rm "$target" alembic heads 2>/dev/null | awk 'NR==1 {print $1}')"
    if [ -n "$old_head" ]; then
      log "Stepping the database back to $old_head (the version being put back is older than safe rollbacks)"
      LMS_IMAGE="$from" $COMPOSE --profile tools run --rm migrate alembic downgrade "$old_head" || return 1
    fi
  fi
  compose_up "$target" || return 1
  healthy || return 1
  setpin LMS_IMAGE "$target"
  setpin LMS_PREV_IMAGE "$from"
}

# ---------------------------------------------------------------------- back to the previous image, by hand
if [ "$ROLLBACK" = 1 ]; then
  NEW_IMAGE="$(pinval LMS_PREV_IMAGE)"
  FROM="$(current_image)"
  [ -n "$NEW_IMAGE" ] || { echo "There is no previous version recorded for $NAME." >&2; record FAILED "no previous version to go back to"; exit 1; }
  docker image inspect "$NEW_IMAGE" >/dev/null 2>&1 || { echo "The previous image $NEW_IMAGE is no longer on this server." >&2; record FAILED "previous image $NEW_IMAGE is gone"; exit 1; }
  log "Rolling back from ${FROM:-?} to $NEW_IMAGE (the database is kept)"
  if rollback_to "$NEW_IMAGE" "$FROM"; then
    record ROLLED_BACK "put back by hand from ${FROM:-?}"
    log "Rolled back OK: now on $NEW_IMAGE"
    exit 0
  fi
  $COMPOSE logs --tail=60 app || true
  record FAILED "the rollback to $NEW_IMAGE did not come up"
  echo "The rollback to $NEW_IMAGE did not come up healthy." >&2
  exit 1
fi

log "1/7 Safety checks"
[ -f "$ENV_FILE" ] || die "$ENV_FILE is missing on the server"
[ "$(envval APP_ENV)" = "production" ] || die "APP_ENV in $ENV_FILE must be 'production'"
DB_URL="$(envval DATABASE_URL)"
[ -n "$DB_URL" ] || die "DATABASE_URL is empty in $ENV_FILE"
case "$DB_URL" in *_test*|*sandbox*) die "$ENV_FILE points at a TEST/sandbox database. Refusing to deploy." ;; esac
if [ -n "$SITE" ]; then
  # an institute must never be pointed at another institute's database
  VERTEX_DB="$(grep -E '^DATABASE_URL_SYNC=' "$CODE_DIR/.env" | tail -1 | sed -E 's#.*/([^/?]+)(\?.*)?$#\1#')"
  SITE_DB="$(envval DATABASE_URL_SYNC | sed -E 's#.*/([^/?]+)(\?.*)?$#\1#')"
  [ -n "$SITE_DB" ] && [ "$SITE_DB" != "$VERTEX_DB" ] || die "$ENV_FILE uses Vertex's database ($SITE_DB). Refusing to deploy."
fi
mkdir -p "$WORK_DIR/var/storage" "$WORK_DIR/backups"
chmod 700 "$WORK_DIR/backups" 2>/dev/null || true
chown -R 1000:1000 "$WORK_DIR/var" 2>/dev/null || true
PREV="$(current_image)"

NEW_IMAGE="${LMS_DEPLOY_IMAGE:-}"
log "2/7 The image"
if [ -n "$NEW_IMAGE" ]; then
  docker image inspect "$NEW_IMAGE" >/dev/null 2>&1 || die "The image $NEW_IMAGE is not on this server (scripts/server/rollout.sh build makes it)."
  echo "$NEW_IMAGE (running now: ${PREV:-nothing})"
elif [ -z "$SITE" ]; then
  LMS_IMAGE=vist-lms:latest $COMPOSE build app
  NEW_IMAGE="vist-lms:latest"
else
  docker image inspect vist-lms:latest >/dev/null 2>&1 || die "The vist-lms image is missing: deploy Vertex first."
  NEW_IMAGE="vist-lms:latest"
fi
export LMS_IMAGE="$NEW_IMAGE"           # every compose command below uses it (the pin file is changed only once it works)
record UPDATING "to $NEW_IMAGE"

if [ "${SKIP_BACKUP:-0}" != "1" ]; then
  log "3/7 Backing up the REAL database (kept in backups/, last 10)"
  PG_URL="$(envval DATABASE_URL_SYNC | sed 's#^postgresql+psycopg://#postgresql://#')"
  STAMP="$(date +%Y%m%d-%H%M%S)"
  docker run --rm -e PGURL="$PG_URL" -v "$WORK_DIR/backups:/backups" postgres:18-alpine \
    sh -c 'pg_dump --format=custom --no-owner "$PGURL" -f /backups/pre-deploy-'"$STAMP"'.dump' \
    || die "Database backup failed. Fix it (or run with SKIP_BACKUP=1 once) - nothing was changed."
  ls -1t "$WORK_DIR"/backups/pre-deploy-*.dump 2>/dev/null | tail -n +11 | xargs -r rm -f
else
  log "3/7 Backup skipped (SKIP_BACKUP=1)"
fi

log "4/7 Applying database migrations to the REAL database"
$COMPOSE --profile tools run --rm migrate || die "Migration failed. The old app is still running; the database was not left half-migrated (each migration is transactional)."

log "5/7 Seeding any new roles/permissions (safe to repeat)"
$COMPOSE run --rm --no-deps app python scripts/seed_permissions.py || die "Permission seeding failed. The old app is still running."

log "6/7 Restarting the app and worker"
compose_up "$NEW_IMAGE" || true

log "7/7 Health and smoke checks"
if healthy; then
  if [ "$PREV" != "$NEW_IMAGE" ]; then setpin LMS_PREV_IMAGE "$PREV"; fi
  setpin LMS_IMAGE "$NEW_IMAGE"
  record UPDATED "OK"
  if [ -z "$SITE" ] && [ -z "${LMS_DEPLOY_IMAGE:-}" ]; then
    docker image prune -f >/dev/null 2>&1 || true
    docker builder prune -af >/dev/null 2>&1 || true
  fi
  curl -s "http://127.0.0.1:$PORT/health/ready"; echo
  log "Deploy finished OK"
  exit 0
fi

$COMPOSE logs --tail=80 app || true
if [ -n "$PREV" ] && [ "$PREV" != "$NEW_IMAGE" ]; then
  printf '\n\033[1;33m==> %sThe new version did not pass its checks: putting back %s\033[0m\n' "${SITE:+[$SITE] }" "$PREV"
  if rollback_to "$PREV" "$NEW_IMAGE"; then
    setpin LMS_PREV_IMAGE ""
    record ROLLED_BACK "$NEW_IMAGE failed its checks; put back on $PREV by itself"
    printf '\n\033[1;31mROLLED BACK%s: %s did not pass its checks; the institute runs %s again.\033[0m\n' "${SITE:+ [$SITE]}" "$NEW_IMAGE" "$PREV" >&2
    exit 3
  fi
  record FAILED "$NEW_IMAGE failed its checks AND the rollback to $PREV did not come up: needs attention now"
  printf '\n\033[1;31mDEPLOY FAILED%s: the new version failed and the rollback to %s did not come up either. Needs attention now.\033[0m\n' "${SITE:+ [$SITE]}" "$PREV" >&2
  exit 1
fi
die "The app did not pass its checks within 60s (see logs above), and there was no earlier version to go back to."
