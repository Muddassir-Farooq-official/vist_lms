#!/usr/bin/env bash
# Safe updates (docs/owner-console.md "Updates"): versions, the waiting update, approval, rollback and holds.
# Runs ON THE VPS as root. Usually through sites.sh:  sudo bash scripts/server/sites.sh rollout <command>
#
#   status                     every institute's version, and the update waiting for approval
#   approve                    roll the waiting update out to everyone else (Vertex first)
#   update <name>              one institute to the waiting update (e.g. after taking it off hold)
#   rollback <name>            one institute back to the version it ran before (the database is kept)
#   hold <name> [reason]       keep an institute on its version: "approve" skips it (e.g. during exams)
#   release <name>             take it off hold (it is updated with the next approval, or with "update <name>")
#   restart <name>             restart one institute's app, worker and sender (a few seconds)
#   off <name> / on <name>     switch an institute off (data kept; updates skip it) / back on, on the version it had
#   logs <name>                its recent warnings and errors, for the owner console (logs/<name>.txt)
#   (link <name>, from the console only: "Add from this server", via sites.sh console-link-auto)
#   requests                   carry out what the owner console asked for (every minute, from sites.sh jobs)
#   build                      (deploy_all.sh) build the image from the code here and tag it with its version
#   cleanup                    (deploy_all.sh) remove old version images no institute uses (the newest 3 are kept)
#
# Everything is kept in /opt/lms-rollout (LMS_ROLLOUT_DIR): pending.env (the waiting update), sites/<name>.env (each
# institute's last update), holds/<name>.env, releases/<tag>.env, log, and requests/ (written by the owner console,
# which has this folder mounted at /rollout). No secrets are kept there.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CODE_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
SITES_DIR="${LMS_SITES_DIR:-/opt/lms-sites}"
ROLLOUT_DIR="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}"
say() { printf '\033[1;34m==>\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
valid_name() { printf '%s' "$1" | grep -Eq '^[a-z][a-z0-9]{1,19}$'; }
valid_image() { printf '%s' "$1" | grep -Eq '^vist-lms:[A-Za-z0-9][A-Za-z0-9._-]{0,80}$'; }
kv() { grep -E "^$2=" "$1" 2>/dev/null | tail -1 | cut -d= -f2-; }
is_site() { [ "$1" = vertex ] || [ -f "$SITES_DIR/$1/site.env" ]; }
pin_file() { if [ "$1" = vertex ]; then echo "$CODE_DIR/.env"; else echo "$SITES_DIR/$1/compose.env"; fi; }
log_line() { printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$1" "$2" "${3:-}" "$(printf '%s' "${4:-}" | tr '\n\t' '  ' | cut -c1-300)" >> "$ROLLOUT_DIR/log"; }
all_names() { echo vertex; local d; [ -d "$SITES_DIR" ] && for d in "$SITES_DIR"/*/; do [ -f "$d/site.env" ] && basename "$d"; done; return 0; }

prepare() {      # the folder, readable by the console (uid 1000 in its container) and writable only in requests/
  mkdir -p "$ROLLOUT_DIR"/{sites,holds,releases,requests,done,logs}
  chmod 755 "$ROLLOUT_DIR" "$ROLLOUT_DIR"/{sites,holds,releases,done,logs}
  chown 1000:1000 "$ROLLOUT_DIR/requests" 2>/dev/null || true
  chmod 770 "$ROLLOUT_DIR/requests"
  touch "$ROLLOUT_DIR/log" "$ROLLOUT_DIR/run.log"; chmod 644 "$ROLLOUT_DIR/log"; chmod 600 "$ROLLOUT_DIR/run.log"
  if [ "$(wc -c < "$ROLLOUT_DIR/run.log")" -gt 5000000 ]; then tail -c 2000000 "$ROLLOUT_DIR/run.log" > "$ROLLOUT_DIR/run.log.1" && mv -f "$ROLLOUT_DIR/run.log.1" "$ROLLOUT_DIR/run.log"; fi
}

# ---------------------------------------------------------------------- build
build() {
  prepare
  local version commit tag name pin cid id
  version="$(grep -m1 -E '"version"' "$CODE_DIR/app/releases.json" | sed -E 's/.*"version": *"([^"]+)".*/\1/')"
  commit="$(grep -m1 -E '"commit"' "$CODE_DIR/app/build_info.json" 2>/dev/null | sed -E 's/.*"commit": *"([0-9a-f]{7}).*/\1/')"
  [ -n "$commit" ] || commit="$(date -u +%Y%m%d%H%M)"
  tag="v${version:-0}-${commit}"
  valid_image "vist-lms:$tag" || die "Could not work out a version tag (got '$tag')."
  # An institute that has never been given a version runs whatever "latest" was: pin it to the image it runs NOW,
  # so that retagging "latest" below can never move it to new code without its migrations.
  for name in $(all_names); do
    pin="$(pin_file "$name")"; [ -f "$pin" ] || continue
    [ -n "$(kv "$pin" LMS_IMAGE)" ] && continue
    if [ "$name" = vertex ]; then cid="$(cd "$CODE_DIR" && docker compose -f docker-compose.prod.yml ps -q app 2>/dev/null | head -1)"
    else cid="$(docker compose -p "lms-$name" -f "$CODE_DIR/docker-compose.prod.yml" --env-file "$pin" ps -q app 2>/dev/null | head -1)"; fi
    [ -n "$cid" ] || continue
    id="$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null)" || continue
    docker tag "$id" "vist-lms:base-$name" && printf 'LMS_IMAGE=vist-lms:base-%s\n' "$name" >> "$pin" && say "$name: kept on the image it runs now (vist-lms:base-$name)"
  done
  say "Building vist-lms:$tag"
  docker build -t "vist-lms:$tag" -t vist-lms:latest "$CODE_DIR" >&2 || die "The build failed: nothing was changed."
  docker builder prune -af >/dev/null 2>&1 || true
  printf 'IMAGE=vist-lms:%s\nVERSION=%s\nCOMMIT=%s\nBUILT_AT=%s\n' "$tag" "$version" "$commit" "$(date -u +%FT%TZ)" > "$ROLLOUT_DIR/releases/$tag.env"
  chmod 644 "$ROLLOUT_DIR/releases/$tag.env"
  log_line - BUILT "vist-lms:$tag" "version $version"
  echo "vist-lms:$tag"
}

# ---------------------------------------------------------------------- what the owner asks
pending_image() { kv "$ROLLOUT_DIR/pending.env" IMAGE; }

approve() {
  local img; img="$(pending_image)"
  [ -n "$img" ] || die "No update is waiting."
  [ "$(kv "$ROLLOUT_DIR/pending.env" STAGE)" = WAITING ] || die "The update $img is not waiting for approval (it is $(kv "$ROLLOUT_DIR/pending.env" STAGE))."
  [ -z "${1:-}" ] || [ "$1" = "$img" ] || die "A newer update ($img) has arrived since: look at it first."
  log_line - APPROVED "$img"
  bash "$CODE_DIR/scripts/deploy_all.sh" --rest "$img"
}

update_one() {
  local name="$1" img="${2:-}"
  is_site "$name" || die "No institute called $name."
  [ -n "$img" ] || img="$(pending_image)"
  [ -n "$img" ] || die "No update is waiting."
  valid_image "$img" && docker image inspect "$img" >/dev/null 2>&1 || die "The image $img is not on this server."
  [ -f "$ROLLOUT_DIR/holds/$name.env" ] && die "$name is on hold: release it first."
  log_line "$name" ASKED "$img" "update"
  bash "$CODE_DIR/scripts/deploy_all.sh" --only "$name" "$img"
}

rollback() {
  local name="$1"
  is_site "$name" || die "No institute called $name."
  log_line "$name" ASKED "" "rollback"
  if [ "$name" = vertex ]; then (cd "$CODE_DIR" && bash scripts/deploy.sh --rollback)
  else (cd "$CODE_DIR" && bash scripts/deploy.sh --site "$name" --rollback); fi
}

hold() {
  local name="$1" reason="${2:-}"
  is_site "$name" || die "No institute called $name."
  reason="$(printf '%s' "$reason" | tr -d '\n\r\t' | cut -c1-200)"
  printf 'NAME=%s\nAT=%s\nREASON=%s\nIMAGE=%s\n' "$name" "$(date -u +%FT%TZ)" "$reason" "$(kv "$(pin_file "$name")" LMS_IMAGE)" > "$ROLLOUT_DIR/holds/$name.env"
  chmod 644 "$ROLLOUT_DIR/holds/$name.env"
  log_line "$name" HELD "" "$reason"
  say "$name is on hold: updates skip it until 'release $name'."
}

release() {
  local name="$1"
  [ -f "$ROLLOUT_DIR/holds/$name.env" ] || die "$name is not on hold."
  rm -f "$ROLLOUT_DIR/holds/$name.env"
  log_line "$name" RELEASED ""
  say "$name is off hold."
}

# ---------------------------------------------------------------------- control one institute
compose_for() {  # the docker compose command of one institute (its pinned version comes from its own env file)
  if [ "$1" = vertex ]; then echo "docker compose --project-directory $CODE_DIR -f $CODE_DIR/docker-compose.prod.yml"
  else echo "docker compose -p lms-$1 -f $CODE_DIR/docker-compose.prod.yml --env-file $SITES_DIR/$1/compose.env"; fi
}
port_of() { if [ "$1" = vertex ]; then echo 8000; else kv "$SITES_DIR/$1/compose.env" LMS_PORT; fi; }
wait_ready() { local i; for i in $(seq 1 30); do curl -fsS "http://127.0.0.1:$(port_of "$1")/health/ready" >/dev/null 2>&1 && return 0; sleep 2; done; return 1; }

restart_one() {
  local name="$1"; is_site "$name" || die "No institute called $name."
  [ "$name" = vertex ] || [ "$(kv "$SITES_DIR/$name/site.env" ENABLED)" != 0 ] || die "$name is switched off: switch it on instead."
  log_line "$name" RESTART "" "asked from the owner console"
  (cd "$CODE_DIR" && $(compose_for "$name") restart app worker sms) >/dev/null 2>&1 || die "The restart did not work."
  wait_ready "$name" || die "$name did not come back within a minute after the restart."
  log_line "$name" RESTARTED "" "OK"; say "$name restarted."
}

off_one() {
  local name="$1"; [ "$name" != vertex ] || die "Vertex cannot be switched off from here (it is the server's own institute)."
  [ -f "$SITES_DIR/$name/site.env" ] || die "No institute called $name."
  (cd "$CODE_DIR" && $(compose_for "$name") stop) >/dev/null 2>&1 || true
  sed -i '/^ENABLED=/d' "$SITES_DIR/$name/site.env"; printf 'ENABLED=0\n' >> "$SITES_DIR/$name/site.env"
  log_line "$name" SWITCHED_OFF "" "data, files and backups kept"; say "$name is switched off."
}

on_one() {
  local name="$1"; [ -f "$SITES_DIR/$name/site.env" ] || die "No institute called $name."
  sed -i '/^ENABLED=/d' "$SITES_DIR/$name/site.env"; printf 'ENABLED=1\n' >> "$SITES_DIR/$name/site.env"
  local img; img="$(kv "$SITES_DIR/$name/compose.env" LMS_IMAGE)"
  if [ -n "$img" ] && docker image inspect "$img" >/dev/null 2>&1; then
    (cd "$CODE_DIR" && LMS_DEPLOY_IMAGE="$img" bash scripts/deploy.sh --site "$name") || die "$name did not start: see the log."
  else (cd "$CODE_DIR" && bash scripts/deploy.sh --site "$name") || die "$name did not start: see the log."; fi
  log_line "$name" SWITCHED_ON "$img" "running again"; say "$name is on again."
}

logs_one() {     # warnings and errors of the last 24 hours (app, worker, sender), newest last, at most 300 lines
  local name="$1"; is_site "$name" || die "No institute called $name."
  mkdir -p "$ROLLOUT_DIR/logs"; chmod 755 "$ROLLOUT_DIR/logs"
  local out="$ROLLOUT_DIR/logs/$name.txt"
  { printf '# %s: warnings and errors of the last 24 hours (app, worker, sender), taken %s\n' "$name" "$(date -u '+%F %T UTC')"
    (cd "$CODE_DIR" && $(compose_for "$name") logs --no-color --since 24h --timestamps app worker sms 2>&1) \
      | grep -iE '"level": *"(warning|error|critical)"|Traceback|ERROR|CRITICAL|Exception' | tail -n 300
  } > "$out.tmp" 2>/dev/null
  # never secrets: drop anything that looks like a password, key or token value
  sed -i -E 's/((password|passwd|secret|token|key|authorization)[^:=]{0,20}[:=] *"?)[^", ]+/\1***/Ig' "$out.tmp"
  mv -f "$out.tmp" "$out"; chmod 644 "$out"
  say "$(($(wc -l < "$out") - 1)) line(s) for $name."
}

# ---------------------------------------------------------------------- the owner console's requests
# Each request is one small file the console writes in requests/: ACTION=approve|update|rollback|hold|release|restart|off|on|logs|link,
# NAME=<institute>, IMAGE=<tag the owner saw>, REASON=<text>, ID=<number>. Everything is checked here again; the
# result goes to done/<id>.env. One request at a time; a running rollout is never started twice.
requests() {
  prepare
  local f
  ls "$ROLLOUT_DIR"/requests/*.req >/dev/null 2>&1 || return 0
  exec 8>"$ROLLOUT_DIR/.lock"; flock -n 8 || return 0
  for f in "$ROLLOUT_DIR"/requests/*.req; do
    [ -f "$f" ] || continue
    local action name img reason id rc=0 out
    action="$(kv "$f" ACTION)"; name="$(kv "$f" NAME)"; img="$(kv "$f" IMAGE)"; reason="$(kv "$f" REASON)"; id="$(basename "$f" .req)"
    rm -f "$f"
    printf '%s' "$id" | grep -Eq '^[0-9A-Za-z_-]{1,40}$' || continue
    { [ -z "$name" ] || valid_name "$name"; } && { [ -z "$img" ] || valid_image "$img"; } || { printf 'RESULT=REFUSED\nDETAIL=bad request\n' > "$ROLLOUT_DIR/done/$id.env"; continue; }
    printf 'RESULT=RUNNING\nACTION=%s\nNAME=%s\nAT=%s\n' "$action" "$name" "$(date -u +%FT%TZ)" > "$ROLLOUT_DIR/done/$id.env"
    case "$action" in
      approve)  out="$(approve "$img" 2>&1 | tee -a "$ROLLOUT_DIR/run.log")" || rc=$? ;;
      update)   out="$(update_one "$name" "$img" 2>&1 | tee -a "$ROLLOUT_DIR/run.log")" || rc=$? ;;
      rollback) out="$(rollback "$name" 2>&1 | tee -a "$ROLLOUT_DIR/run.log")" || rc=$? ;;
      hold)     out="$(hold "$name" "$reason" 2>&1)" || rc=$? ;;
      release)  out="$(release "$name" 2>&1)" || rc=$? ;;
      restart)  out="$(restart_one "$name" 2>&1)" || rc=$? ;;
      off)      out="$(off_one "$name" 2>&1 | tee -a "$ROLLOUT_DIR/run.log")" || rc=$? ;;
      on)       out="$(on_one "$name" 2>&1 | tee -a "$ROLLOUT_DIR/run.log")" || rc=$? ;;
      logs)     out="$(logs_one "$name" 2>&1)" || rc=$? ;;
      link)     out="$(bash "$CODE_DIR/scripts/server/sites.sh" console-link-auto "$name" 2>&1)" || rc=$? ;;
      *)        out="unknown action"; rc=2 ;;
    esac
    printf 'RESULT=%s\nACTION=%s\nNAME=%s\nAT=%s\nDETAIL=%s\n' "$([ "$rc" = 0 ] && echo OK || echo FAILED)" "$action" "$name" "$(date -u +%FT%TZ)" \
      "$(printf '%s' "$out" | sed 's/\x1b\[[0-9;]*m//g' | grep -v '^\s*$' | tail -4 | tr '\n\t' '  ' | cut -c1-400)" > "$ROLLOUT_DIR/done/$id.env"
    chmod 644 "$ROLLOUT_DIR/done/$id.env"
  done
  ls -1t "$ROLLOUT_DIR"/done/*.env 2>/dev/null | tail -n +101 | xargs -r rm -f
}

# ---------------------------------------------------------------------- reports
status() {
  local name pin img prev st
  printf '%-14s %-32s %-12s %s\n' INSTITUTE VERSION LAST "ON HOLD / NOTE"
  for name in $(all_names); do
    pin="$(pin_file "$name")"; img="$(kv "$pin" LMS_IMAGE)"; prev="$(kv "$pin" LMS_PREV_IMAGE)"
    st="$(kv "$ROLLOUT_DIR/sites/$name.env" STATUS)"
    printf '%-14s %-32s %-12s %s\n' "$name" "${img:-latest}" "${st:--}" \
      "$([ -f "$ROLLOUT_DIR/holds/$name.env" ] && echo "ON HOLD: $(kv "$ROLLOUT_DIR/holds/$name.env" REASON)")${prev:+ (before: $prev)}"
  done
  [ -f "$ROLLOUT_DIR/pending.env" ] && printf '\nNewest update: %s (%s) %s\n' "$(pending_image)" "$(kv "$ROLLOUT_DIR/pending.env" STAGE)" "$(kv "$ROLLOUT_DIR/pending.env" DETAIL)"
  return 0
}

cleanup() {      # old version images that no institute runs or could roll back to (the newest 3 versions are kept)
  local keep img name pin
  keep=" vist-lms:latest $(pending_image) "
  for name in $(all_names); do
    pin="$(pin_file "$name")"; keep="$keep $(kv "$pin" LMS_IMAGE) $(kv "$pin" LMS_PREV_IMAGE) "
  done
  for img in $(docker images --format '{{.Repository}}:{{.Tag}}' vist-lms 2>/dev/null | grep -E '^vist-lms:v' | sort -V -r | tail -n +4); do
    case "$keep" in *" $img "*) ;; *) docker rmi "$img" >/dev/null 2>&1 && say "removed $img" ;; esac
  done
  for img in $(ls -1t "$ROLLOUT_DIR"/releases/*.env 2>/dev/null | tail -n +21); do rm -f "$img"; done
  return 0
}

[ "$(id -u)" = 0 ] || [ "${LMS_ROLLOUT_ANY_USER:-0}" = 1 ] || die "Run it as root: sudo bash $0 ${1:-status}"
cmd="${1:-status}"; shift || true
case "$cmd" in
  build) build ;;
  approve) approve "${1:-}" ;;
  update) [ -n "${1:-}" ] || die "Use: rollout.sh update <name>"; valid_name "$1" || die "Bad name."; update_one "$1" "${2:-}" ;;
  rollback) [ -n "${1:-}" ] || die "Use: rollout.sh rollback <name>"; valid_name "$1" || die "Bad name."; rollback "$1" ;;
  hold) [ -n "${1:-}" ] || die "Use: rollout.sh hold <name> [reason]"; valid_name "$1" || die "Bad name."; prepare; hold "$1" "${2:-}" ;;
  release) [ -n "${1:-}" ] || die "Use: rollout.sh release <name>"; valid_name "$1" || die "Bad name."; release "$1" ;;
  requests) requests ;;
  prepare) prepare ;;
  restart|off|on|logs) [ -n "${1:-}" ] && valid_name "$1" || die "Use: rollout.sh $cmd <name>"; prepare
    case "$cmd" in restart) restart_one "$1" ;; off) off_one "$1" ;; on) on_one "$1" ;; logs) logs_one "$1" ;; esac ;;
  status) status ;;
  cleanup) cleanup ;;
  *) die "Unknown command '$cmd'. Use: status | approve | update <name> | rollback <name> | hold <name> [reason] | release <name>" ;;
esac
