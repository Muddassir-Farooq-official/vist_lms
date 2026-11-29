#!/usr/bin/env bash
# Runs ON THE VPS. Updates the institutes on this server, safely:
#
#   bash scripts/deploy_all.sh                    (GitHub Actions, after copying the new code)
#       1. Builds the new image once and tags it with its version (scripts/server/rollout.sh build).
#       2. EARLY institutes first: the demo institutes (sites.sh add-demo), or any marked with "sites.sh early <name> on".
#          Each is backed up, migrated, restarted and checked; one that fails its checks is put back on its previous
#          version by itself (scripts/deploy.sh).
#       3. Then it STOPS and waits for your approval: owner console -> Updates -> "Roll out to everyone"
#          (or on the server: sudo bash scripts/server/sites.sh rollout approve). Real institutes are not touched.
#       With no early institute on the server, everyone is updated straight away, as in step 4.
#
#   bash scripts/deploy_all.sh --rest <image>     (after your approval) 4. everyone else: Vertex first - if Vertex
#       fails nothing else is touched - then every other institute, one at a time. Institutes on hold
#       (sites.sh rollout hold <name>) and switched-off ones are skipped. One failing does not stop the others.
#
#   bash scripts/deploy_all.sh --only <name> <image>    one institute (vertex or a name) to that image
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
SITES_DIR="${LMS_SITES_DIR:-/opt/lms-sites}"
ROLLOUT_DIR="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}"
MODE=all; IMAGE=""; ONLY=""
case "${1:-}" in
  --rest) MODE=rest; IMAGE="${2:-}"; [ -n "$IMAGE" ] || { echo "Use: deploy_all.sh --rest <image>" >&2; exit 2; } ;;
  --only) MODE=only; ONLY="${2:-}"; IMAGE="${3:-}"; [ -n "$ONLY" ] && [ -n "$IMAGE" ] || { echo "Use: deploy_all.sh --only <name> <image>" >&2; exit 2; } ;;
  "") ;;
  *) echo "Use: deploy_all.sh [--rest <image> | --only <name> <image>]" >&2; exit 2 ;;
esac

site_val() { grep -E "^$2=" "$SITES_DIR/$1/site.env" 2>/dev/null | tail -1 | cut -d= -f2-; }
enabled() { [ "$1" = vertex ] || [ "$(site_val "$1" ENABLED)" != 0 ]; }
is_early() {   # demo institutes are early unless switched off with "sites.sh early <name> off"
  [ "$1" = vertex ] && return 1
  local e; e="$(site_val "$1" EARLY)"
  [ "$e" = 1 ] || { [ "$e" != 0 ] && [ "$(site_val "$1" DEMO)" = 1 ]; }
}
held() { [ -f "$ROLLOUT_DIR/holds/$1.env" ]; }
site_names() {
  local dir
  [ -d "$SITES_DIR" ] || return 0
  for dir in "$SITES_DIR"/*/; do [ -f "$dir/site.env" ] && basename "$dir"; done
}
pending() {    # pending STAGE DETAIL: what the owner console shows as the waiting update
  mkdir -p "$ROLLOUT_DIR" 2>/dev/null || return 0
  local rel="$ROLLOUT_DIR/releases/${IMAGE#vist-lms:}.env"
  { printf 'IMAGE=%s\nSTAGE=%s\nAT=%s\nDETAIL=%s\n' "$IMAGE" "$1" "$(date -u +%FT%TZ)" "${2:-}"
    if [ -f "$rel" ]; then grep -E '^(VERSION|COMMIT|BUILT_AT)=' "$rel"; fi
  } > "$ROLLOUT_DIR/pending.env.tmp" 2>/dev/null && mv -f "$ROLLOUT_DIR/pending.env.tmp" "$ROLLOUT_DIR/pending.env" && chmod 644 "$ROLLOUT_DIR/pending.env" 2>/dev/null
  printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "-" "$1" "$IMAGE" "${2:-}" >> "$ROLLOUT_DIR/log" 2>/dev/null || true
}
ok=(); failed=(); rolled=(); skipped=(); heldl=()
deploy_one() {   # deploy_one NAME -> 0 ok, 3 rolled back, else failed
  printf '\n\033[1;35m######## %s ########\033[0m\n' "$1"
  local rc=0
  if [ "$1" = vertex ]; then LMS_DEPLOY_IMAGE="$IMAGE" bash scripts/deploy.sh || rc=$?
  else LMS_DEPLOY_IMAGE="$IMAGE" bash scripts/deploy.sh --site "$1" || rc=$?; fi
  case "$rc" in 0) ok+=("$1") ;; 3) rolled+=("$1") ;; *) failed+=("$1") ;; esac
  return "$rc"
}
rest() {         # Vertex first (it stops the rest if it fails), then every other institute that is not early or held
  local name
  if held vertex; then heldl+=(vertex)
  elif ! deploy_one vertex; then
    printf '\n\033[1;31mVertex failed, so no other institute was touched (they keep running the version they had).\033[0m\n' >&2
    return 1
  fi
  for name in $(site_names); do
    if ! enabled "$name"; then skipped+=("$name"); continue; fi
    if [ "$MODE" = rest ] && is_early "$name"; then continue; fi      # early ones already have it
    if held "$name"; then heldl+=("$name"); continue; fi
    deploy_one "$name" || true
  done
}

status=0
case "$MODE" in
  all)
    IMAGE="$(bash scripts/server/rollout.sh build | tail -1)" || IMAGE=""
    if [ -z "$IMAGE" ]; then echo "Building the new image failed: nothing was changed." >&2; exit 1; fi
    early=()
    for name in $(site_names); do enabled "$name" && is_early "$name" && early+=("$name"); done
    if [ ${#early[@]} -gt 0 ]; then
      for name in "${early[@]}"; do deploy_one "$name" || true; done
      if [ ${#failed[@]} -eq 0 ] && [ ${#rolled[@]} -eq 0 ]; then
        pending WAITING "early: ${early[*]}"
        waiting=1
      else
        pending FAILED_EARLY "failed on: ${failed[*]} ${rolled[*]}"
        status=1
      fi
    else
      MODE=rest_all
      pending ROLLING "everyone (no early institute on this server)"
      rest || status=1
      [ ${#failed[@]} -gt 0 ] || [ ${#rolled[@]} -gt 0 ] && status=1
      if [ "$status" = 0 ]; then pending DONE "everyone"; else pending PARTLY "failed: ${failed[*]} ${rolled[*]}"; fi
    fi
    ;;
  rest)
    pending ROLLING "everyone else (approved)"
    rest || status=1
    [ ${#failed[@]} -gt 0 ] || [ ${#rolled[@]} -gt 0 ] && status=1
    if [ "$status" = 0 ]; then pending DONE "everyone${heldl[*]:+, except on hold: ${heldl[*]}}"; else pending PARTLY "failed: ${failed[*]} ${rolled[*]}"; fi
    ;;
  only)
    deploy_one "$ONLY" || status=1
    ;;
esac

# the server's scheduled jobs (nightly backups, monthly restore test, Backups-page requests, console requests)
sched="skipped (deploy is not running as root: run 'sudo bash scripts/server/sites.sh schedule' once)"
if [ "$MODE" != only ] && [ "$(id -u)" = "0" ]; then
  if bash scripts/server/sites.sh schedule >/dev/null 2>&1; then sched="up to date"; else sched="could not be updated (run: bash scripts/server/sites.sh schedule)"; fi
fi
# the owner console (docs/owner-console.md), if this server has it: restarted with the new code. Never fails the deploy.
console="not set up on this server"
if [ "$MODE" = all ] && [ -f "${LMS_CONSOLE_DIR:-/opt/lms-console}/console.env" ]; then
  if [ "$(id -u)" = "0" ] && bash scripts/server/sites.sh console-restart >/dev/null 2>&1; then console="OK"
  else console="did not restart (run: sudo bash scripts/server/sites.sh console-restart)"; fi
fi
[ "$MODE" = all ] && bash scripts/server/rollout.sh cleanup >/dev/null 2>&1 || true

printf '\n\033[1;34m==> Summary\033[0m\n'
printf '  Version: %s\n' "$IMAGE"
[ "$MODE" != only ] && printf '  Scheduled jobs: %s\n' "$sched"
[ "$MODE" = all ] && printf '  Owner console: %s\n' "$console"
[ ${#ok[@]} -gt 0 ] && printf '  OK: %s\n' "${ok[*]}"
[ ${#heldl[@]} -gt 0 ] && printf '  On hold (kept on their version): %s\n' "${heldl[*]}"
[ ${#skipped[@]} -gt 0 ] && printf '  Switched off (skipped): %s\n' "${skipped[*]}"
[ ${#rolled[@]} -gt 0 ] && printf '\033[1;31m  ROLLED BACK (failed their checks, back on their previous version): %s\033[0m\n' "${rolled[*]}" >&2
[ ${#failed[@]} -gt 0 ] && printf '\033[1;31m  FAILED: %s (see the log above)\033[0m\n' "${failed[*]}" >&2
if [ "${waiting:-0}" = 1 ]; then
  printf '\n\033[1;32m  The early institutes (%s) run the new version and passed their checks.\n  Every other institute WAITS for your approval: owner console -> Updates -> "Roll out to everyone"\n  (or on the server: sudo bash scripts/server/sites.sh rollout approve).\033[0m\n' "${early[*]}"
fi
exit "$status"
