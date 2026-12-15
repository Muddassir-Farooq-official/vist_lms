#!/usr/bin/env bash
# Several institutes on one server (docs/multi-institute.md). Run ON THE VPS as root, from anywhere:
#
#   bash /opt/vist-lms/scripts/server/sites.sh list                       every institute: address, port, health, memory, last backup
#   bash /opt/vist-lms/scripts/server/sites.sh add <name> "<Full institute name>"
#                                                                         same, on a free temporary address <name>.<server-ip>.sslip.io
#   bash /opt/vist-lms/scripts/server/sites.sh add <name> <domain> "<Full institute name>"
#                                                                         a new institute: own database + user, own secrets, own files,
#                                                                         own port and Redis, nginx + HTTPS, first admin, backups
#   bash /opt/vist-lms/scripts/server/sites.sh add-demo <name> "<Institute name>"
#                                                                         a DEMO site demo-<name>.<server-ip>.sslip.io filled with
#                                                                         sample data, to show an institute before it signs up
#   bash /opt/vist-lms/scripts/server/sites.sh demo-finance <name>            add sample fees, expenses, payroll and store data to
#                                                                         a DEMO site that has students and staff (adds only)
#                                                                         (its own database; never mixed with a real institute)
#   bash /opt/vist-lms/scripts/server/sites.sh https <name>               (again) get the HTTPS certificate once the domain points here
#   bash /opt/vist-lms/scripts/server/sites.sh domain <name|vertex> <new-domain>
#                                                                         move to its official domain; the old address redirects there
#   bash /opt/vist-lms/scripts/server/sites.sh disable <name>             stop it (data kept; deploys skip it); "enable" starts it again
#   bash /opt/vist-lms/scripts/server/sites.sh backups-setup              one backup account (Backblaze B2 or Google Drive), an encrypted
#                                                                         folder per institute with its own passwords, nightly at 2:30 AM PKT
#   bash /opt/vist-lms/scripts/server/sites.sh backups-switch             move every institute's backups to Backblaze B2 (same passwords)
#   bash /opt/vist-lms/scripts/server/sites.sh backup <name|vertex>       back one institute up now;  verify <name|vertex>  test-restore it
#   bash /opt/vist-lms/scripts/server/sites.sh backup-all                 every institute, one after another (the nightly job)
#   bash /opt/vist-lms/scripts/server/sites.sh verify-all                 test-restore every institute's newest backup (monthly job)
#   bash /opt/vist-lms/scripts/server/sites.sh jobs                       the owner console's requests to an institute (every minute)
#   bash /opt/vist-lms/scripts/server/sites.sh schedule                   install / refresh those scheduled jobs (every deploy does it)
#   bash /opt/vist-lms/scripts/server/sites.sh console-setup <domain>     the owner console (docs/owner-console.md): owner sign-in with a
#                                                                         code from an authenticator app, nginx + HTTPS, nightly copy
#   bash /opt/vist-lms/scripts/server/sites.sh console-link <name|vertex> give one institute a key for the owner console (shown once)
#   bash /opt/vist-lms/scripts/server/sites.sh console-password           change the owner's password (and, if you like, the code app)
#   bash /opt/vist-lms/scripts/server/sites.sh console-restart            restart the console with the newest code (every deploy does it)
#   bash /opt/vist-lms/scripts/server/sites.sh rollout [status|approve|update <name>|rollback <name>|hold <name> [reason]|release <name>]
#                                                                         safe updates (scripts/server/rollout.sh): the demo first, the
#                                                                         rest after your approval; roll back, hold an institute
#   bash /opt/vist-lms/scripts/server/sites.sh early <name> on|off        get updates first, before approval (demo sites are on)
#
# Vertex is the institute in /opt/vist-lms (port 8000) and is never changed by "add". The others live in
# /opt/lms-sites/<name>/: .env (secrets, mode 600), compose.env (port, files, workers), site.env (domain, name),
# var/storage (uploads) and backups/. Passwords are never printed, except the ones you must write down (shown once).
set -uo pipefail

CODE_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
SITES_DIR="${LMS_SITES_DIR:-/opt/lms-sites}"
PG_IMAGE="postgres:18-alpine"
RCLONE_IMAGE="rclone/rclone:1.68"
RCLONE_DIR="/root/.config/rclone"
STORE_CONF="$SITES_DIR/backup-store.conf"
FIRST_PORT=8001
NEED_MB=900                   # memory one more institute needs with 2 web workers (app + worker + sms + redis)
RESERVED="vertex vist admin www api mail root lms sites"

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32mOK\033[0m  %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\n\033[1;31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }
need_root() { [ "$(id -u)" = "0" ] || die "Run as root (sudo)."; }
confirm() { printf '\n%s\nType YES to go ahead: ' "$1"; read -r a; [ "$a" = "YES" ] || die "Nothing was changed."; }
rnd() { openssl rand -base64 48 | tr -d '/+=\n' | cut -c1-"$1"; }
envget() { [ -f "$2" ] && grep -E "^$1=" "$2" | tail -1 | cut -d= -f2- | sed -e 's/[[:space:]]\{1,\}#.*$//' -e 's/^["'\'']//' -e 's/["'\'']$//'; }
# setkey FILE KEY VALUE-VAR: set KEY=<value of the variable named VALUE-VAR> in FILE without printing the value
setkey() {
  F="$1" K="$2" V="${!3}" python3 - <<'PY'
import os, re
f, k, v = os.environ["F"], os.environ["K"], os.environ["V"]
lines = open(f).read().splitlines() if os.path.exists(f) else []
out, done = [], False
for line in lines:
    if re.match(rf"^{re.escape(k)}=", line):
        if not done:
            out.append(f"{k}={v}"); done = True
        continue
    out.append(line)
if not done:
    out.append(f"{k}={v}")
open(f, "w").write("\n".join(out) + "\n")
PY
}
rclone_run() { docker run --rm -i -v "$RCLONE_DIR:/config/rclone" "$RCLONE_IMAGE" "$@"; }
# Write one rclone remote: rc_section NAME TYPE, its settings as key=value lines on stdin, so keys, tokens and
# passwords never appear on a command line (ps, logs). Replaces a remote of the same name.
rc_section() {
  local f="$RCLONE_DIR/rclone.conf"; touch "$f"; chmod 600 "$f"
  NAME="$1" TYPE="$2" F="$f" python3 -c '
import configparser, os, sys
f = os.environ["F"]; c = configparser.RawConfigParser(); c.optionxform = str; c.read(f)
n = os.environ["NAME"]
if c.has_section(n):
    c.remove_section(n)
c.add_section(n); c.set(n, "type", os.environ["TYPE"])
for line in sys.stdin.read().splitlines():
    if "=" in line:
        k, v = line.split("=", 1); c.set(n, k, v)
with open(f, "w") as fh:
    c.write(fh)
'
}
obscure() { printf '%s' "$1" | rclone_run obscure -; }      # rclone's own scrambling for passwords kept in its config
site_compose() { echo "docker compose -p lms-$1 -f $CODE_DIR/docker-compose.prod.yml --env-file $SITES_DIR/$1/compose.env"; }
vertex_pgurl() { envget DATABASE_URL_SYNC "$CODE_DIR/.env" | sed 's#^postgresql+psycopg://#postgresql://#'; }
valid_name() { printf '%s' "$1" | grep -Eq '^[a-z][a-z0-9]{1,19}$'; }
site_dir() { [ "$1" = "vertex" ] && echo "$CODE_DIR" || echo "$SITES_DIR/$1"; }
all_names() { echo vertex; for d in "$SITES_DIR"/*/; do [ -f "$d/site.env" ] && basename "$d"; done; return 0; }

# SQL on stdin, run as a database administrator on Vertex's PostgreSQL server ($1 = database, default postgres).
# First with Vertex's own database user (if it may create roles and databases), else as the local "postgres" user.
pg_admin() {
  local db="${1:-postgres}" url
  url="$(URL="$(vertex_pgurl)" DB="$db" python3 -c 'import os;from urllib.parse import urlsplit,urlunsplit;u=urlsplit(os.environ["URL"]);print(urlunsplit(u._replace(path="/"+os.environ["DB"])))')"
  if [ "${PG_ADMIN_MODE:-}" = "local" ]; then
    sudo -u postgres psql -v ON_ERROR_STOP=1 -qtA -d "$db"
  else
    docker run --rm -i -e PGURL="$url" "$PG_IMAGE" sh -c 'psql "$PGURL" -v ON_ERROR_STOP=1 -qtA'
  fi
}
choose_pg_admin() {
  local can
  can="$(echo "SELECT (rolsuper OR (rolcreaterole AND rolcreatedb))::int FROM pg_roles WHERE rolname = current_user;" | PG_ADMIN_MODE="" pg_admin 2>/dev/null)"
  if [ "$can" = "1" ]; then PG_ADMIN_MODE=remote; ok "database administrator: Vertex's database user"; return; fi
  if id postgres >/dev/null 2>&1 && command -v psql >/dev/null && echo "SELECT 1;" | sudo -u postgres psql -qtA -d postgres >/dev/null 2>&1; then
    PG_ADMIN_MODE=local; ok "database administrator: the local postgres user"; return
  fi
  die "Neither Vertex's database user nor the local 'postgres' user may create databases. Send me the output of: sudo -u postgres psql -c '\\du'"
}

# ------------------------------------------------------------------ list
list() {
  printf '\n%-10s %-34s %-6s %-9s %-10s %s\n' "INSTITUTE" "ADDRESS" "PORT" "HEALTH" "MEMORY" "LAST BACKUP"
  local name dir port addr health mem last
  for name in $(all_names); do
    dir="$(site_dir "$name")"
    if [ "$name" = vertex ]; then port=8000; addr="$(envget PUBLIC_URL "$dir/.env")"; proj="vist-lms"
    else port="$(envget LMS_PORT "$dir/compose.env")"; addr="https://$(envget DOMAIN "$dir/site.env")"; proj="lms-$name"
      grep -qx 'ENABLED=0' "$dir/site.env" && addr="$addr (switched off)"
      grep -qx 'DEMO=1' "$dir/site.env" && addr="$addr (demo)"; fi
    health="down"; curl -fsS "http://127.0.0.1:$port/health/ready" >/dev/null 2>&1 && health="healthy"
    mem="$(docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' 2>/dev/null | awk -v p="$proj-" '
      index($1, p) == 1 { v = $2; m = 1; if (v ~ /GiB$/) m = 1024; else if (v ~ /KiB$/) m = 1 / 1024; sub(/[KMG]iB$/, "", v); s += v * m }
      END { printf "%d MB", s }')"
    last="$(tail -n 50 "$dir/backups/backup.log" 2>/dev/null | grep -E 'Backup OK|FAILED' | tail -1 | cut -c1-16)"
    printf '%-10s %-34s %-6s %-9s %-10s %s\n' "$name" "${addr:-?}" "$port" "$health" "$mem" "${last:-never}"
  done
  printf '\nMemory free for more: %s MB (one more institute needs about %s MB)\n' "$(free -m | awk '/^Mem:/ {print $7}')" "$NEED_MB"
}

# ------------------------------------------------------------------ add
add() {
  need_root
  local name="${1:-}" domain="${2:-}" title="${3:-}"
  if [ -n "$name" ] && [ -n "$domain" ] && [ -z "$title" ]; then        # no domain given: a free temporary address
    title="$domain"; domain="$name.$(temp_suffix)" || die "Could not work out this server's public IP address for the temporary address."
  fi
  [ -n "$name" ] && [ -n "$domain" ] && [ -n "$title" ] || die 'Use: sites.sh add <name> "<Full institute name>"   (temporary address <name>.<ip>.sslip.io)
  or:  sites.sh add <name> <domain> "<Full institute name>"   e.g. sites.sh add abc lms.abccollege.edu.pk "ABC College of Nursing"'
  valid_name "$name" || die "The short name must be 2-20 lower-case letters/digits, starting with a letter (e.g. abc, kcon2)."
  case " $RESERVED " in *" $name "*) die "'$name' is reserved; choose another short name.";; esac
  printf '%s' "$title" | grep -Eq '^[A-Za-z0-9 .,&()/-]{3,120}$' || die "The institute name may use letters, digits, spaces and . , & ( ) / - only."
  printf '%s' "$domain" | grep -Eq '^([a-z0-9-]+\.)+[a-z]{2,}$' || die "That domain does not look right (e.g. lms.abccollege.edu.pk, lower-case, no https://)."
  local dir="$SITES_DIR/$name"
  [ -e "$dir" ] && die "$dir already exists. Choose another name (or see the guide to remove a half-made one)."
  for d in "$SITES_DIR"/*/; do [ -f "$d/site.env" ] && [ "$(envget DOMAIN "$d/site.env")" = "$domain" ] && die "$domain is already used by $(basename "$d")."; done
  [ -f "$CODE_DIR/.env" ] || die "Vertex's .env was not found in $CODE_DIR."
  docker image inspect vist-lms:latest >/dev/null 2>&1 || die "The vist-lms image is missing: deploy Vertex once first."
  command -v python3 >/dev/null || die "python3 is needed."

  say "Checks"
  local free_mb; free_mb="$(free -m | awk '/^Mem:/ {print $7}')"
  if [ "$free_mb" -lt $((NEED_MB + 300)) ]; then
    warn "only $free_mb MB of memory is free; one more institute needs about $NEED_MB MB."
    confirm "The server may become slow for EVERY institute. Continue anyway?"
  else ok "memory: $free_mb MB free"; fi
  local ip_dns ips; ip_dns="$(getent ahostsv4 "$domain" | awk '{print $1; exit}')"; ips="$(hostname -I 2>/dev/null) $(curl -fsS -m 5 https://api.ipify.org 2>/dev/null || true)"
  local dns_ok=1
  if [ -z "$ip_dns" ]; then warn "$domain does not point anywhere yet (no DNS A record)."; dns_ok=0
  elif ! printf ' %s ' "$ips" | grep -q " $ip_dns "; then warn "$domain points to $ip_dns, not to this server ($ips)."; dns_ok=0
  else ok "$domain points to this server ($ip_dns)"; fi
  [ $dns_ok = 1 ] || warn "Everything else is set up now; HTTPS waits until the domain points here (then: sites.sh https $name)."
  choose_pg_admin
  local port=$FIRST_PORT
  while grep -qs "^LMS_PORT=$port$" "$SITES_DIR"/*/compose.env || ss -ltn 2>/dev/null | grep -q ":$port "; do port=$((port + 1)); done
  ok "port $port"

  local db="lms_$name" role="lms_$name"
  [ "$(echo "SELECT count(*) FROM pg_database WHERE datname = '$db';" | pg_admin)" = "0" ] || die "A database called $db already exists. Nothing was changed."
  [ "$(echo "SELECT count(*) FROM pg_roles WHERE rolname = '$role';" | pg_admin)" = "0" ] || die "A database user called $role already exists. Nothing was changed."
  local kind="institute"; [ "${DEMO:-0}" = 1 ] && kind="DEMO site (sample data only)"
  confirm "Add $kind '$title' as '$name':
  address    https://$domain   (nginx site lms-$name, port $port on this server only)
  database   $db with its own user $role and a new random password (Vertex's database is not touched)
  files      $dir
It does not stop or change Vertex or any other institute."

  # From here on, anything that fails is undone, so the next try starts clean.
  UNDO_DB=""; UNDO_DIR=""; UNDO_NGINX=""
  trap 'rc=$?; [ $rc -ne 0 ] && undo_add "$name"; exit $rc' EXIT

  say "1/8 Database and its own user"
  local dbpw; dbpw="$(rnd 32)"
  printf "CREATE ROLE %s LOGIN PASSWORD '%s' NOSUPERUSER NOCREATEDB NOCREATEROLE;\nCREATE DATABASE %s OWNER %s ENCODING 'UTF8' TEMPLATE template0;\nREVOKE ALL ON DATABASE %s FROM PUBLIC;\n" \
    "$role" "$dbpw" "$db" "$role" "$db" | pg_admin >/dev/null || die "Could not create the database."
  UNDO_DB="$db"
  echo "CREATE EXTENSION IF NOT EXISTS pg_trgm;" | pg_admin "$db" >/dev/null || die "Could not add the pg_trgm extension."
  ok "database $db, user $role"
  say "2/8 Folders and settings (secrets are new and random; nothing is copied from Vertex except harmless defaults)"
  mkdir -p "$dir/var/storage" "$dir/backups"; UNDO_DIR="$dir"
  chmod 750 "$dir"; chmod 700 "$dir/backups"; chown -R 1000:1000 "$dir/var"
  local vurl host jwt
  vurl="$(vertex_pgurl)"
  host="$(URL="$vurl" python3 -c 'import os;from urllib.parse import urlsplit;u=urlsplit(os.environ["URL"]);print(u.hostname+(":"+str(u.port) if u.port else ""))')"
  jwt="$(rnd 64)"
  : > "$dir/.env"; chmod 600 "$dir/.env"
  local K V
  for K in APP_ENV DEBUG INSTITUTE_TIMEZONE STORAGE_BACKEND STORAGE_LOCAL_PATH DB_POOL_SIZE DB_MAX_OVERFLOW TRUSTED_PROXIES SMS_NUMBER_FORMAT SMS_PROVIDER_METHOD; do
    V="$(envget "$K" "$CODE_DIR/.env")"; [ -n "$V" ] && setkey "$dir/.env" "$K" V
  done
  V=production; setkey "$dir/.env" APP_ENV V
  V=false; setkey "$dir/.env" DEBUG V; setkey "$dir/.env" ENABLE_STUDENT_PAYMENT_SIMULATION V
  V=true; setkey "$dir/.env" COOKIE_SECURE V
  # its own name everywhere (pages, receipts, the installed app): without INSTITUTE_NAME it would show the built-in
  # default, Vertex's name. The administrator can change both later in Settings -> Institute.
  V="\"$title\""; setkey "$dir/.env" INSTITUTE_NAME V
  V="\"${LMS_APP_NAME:-$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]') LMS}\""; setkey "$dir/.env" APP_NAME V
  # its own fixed-asset tags (ABC-IT-0001); Vertex keeps VIST, the built-in default
  V="$(printf '%s' "${LMS_TAG_PREFIX:-$name}" | tr '[:lower:]' '[:upper:]' | cut -c1-6)"; setkey "$dir/.env" ASSET_TAG_PREFIX V
  # A demo site: sample data may be added although APP_ENV is production, and every page shows a "Demo site" ribbon.
  if [ "${DEMO:-0}" = 1 ]; then V=true; setkey "$dir/.env" DEMO_SITE V; fi
  V="https://$domain"; setkey "$dir/.env" PUBLIC_URL V; setkey "$dir/.env" CORS_ORIGINS V
  V="postgresql+asyncpg://$role:$dbpw@$host/$db"; setkey "$dir/.env" DATABASE_URL V
  V="postgresql+psycopg://$role:$dbpw@$host/$db"; setkey "$dir/.env" DATABASE_URL_SYNC V
  # Migrations go through psycopg, not asyncpg: building a brand-new database runs ~130 migrations in one session, and
  # through asyncpg one statement right after an enum change was sent twice on the server ("column already exists").
  setkey "$dir/.env" MIGRATION_DATABASE_URL V
  setkey "$dir/.env" JWT_SECRET jwt
  V="lmsbk-$name:"; setkey "$dir/.env" BACKUP_REMOTE V
  V="$(envget VAPID_SUBJECT "$CODE_DIR/.env")"; [ -n "$V" ] && setkey "$dir/.env" VAPID_SUBJECT V
  unset dbpw jwt
  cat > "$dir/compose.env" <<EOF
# Read by docker compose for this institute (scripts/deploy.sh --site $name). No secrets here.
LMS_ENV_FILE=$dir/.env
LMS_STORAGE=$dir/var/storage
LMS_PORT=$port
LMS_WEB_WORKERS=2
EOF
  cat > "$dir/site.env" <<EOF
NAME=$name
DOMAIN=$domain
TITLE="$title"
ADDED=$(date +%F)
ENABLED=1
DEMO=${DEMO:-0}
EOF
  ok "$dir"

  local C; C="$(site_compose "$name")"
  say "3/8 Checking the new database can be reached from the app containers"
  $C run --rm --no-deps app python -c "import asyncio,sqlalchemy as sa;from sqlalchemy.ext.asyncio import create_async_engine;from app.core.config import settings
async def m():
    e=create_async_engine(settings.database_url)
    async with e.connect() as c: await c.execute(sa.text('select 1'))
    await e.dispose()
asyncio.run(m())" >/dev/null 2>&1 \
    || die "The app cannot log in to $db as $role. PostgreSQL's pg_hba.conf probably lists Vertex's database/user only: add a line like
    host  $db  $role  172.16.0.0/12  scram-sha-256
(and the same for 192.168.0.0/16), reload PostgreSQL (systemctl reload postgresql), then run this command again."
  ok "connected"

  say "4/8 Push-notification keys"
  local out; out="$($C run --rm --no-deps app python scripts/push_keys.py 2>/dev/null)" || die "Could not make push keys."
  local vpub vpriv; vpub="$(printf '%s\n' "$out" | sed -n 's/^VAPID_PUBLIC_KEY=//p')"; vpriv="$(printf '%s\n' "$out" | sed -n 's/^VAPID_PRIVATE_KEY=//p')"
  [ -n "$vpub" ] && [ -n "$vpriv" ] || die "Could not read the push keys."
  setkey "$dir/.env" VAPID_PUBLIC_KEY vpub; setkey "$dir/.env" VAPID_PRIVATE_KEY vpriv; unset vpriv out
  ok "made"

  say "5/8 Tables (migrations), roles and the first administrator"
  local try; for try in 1 2 3; do       # each try continues from the last migration that finished
    $C --profile tools run --rm migrate > "$dir/backups/migrate.log" 2>&1 && break
    [ "$try" = 3 ] && { tail -n 25 "$dir/backups/migrate.log"; die "Migrations failed on the new database (log above)."; }
    warn "migrations stopped (try $try of 3), continuing ..."
  done
  LMS_ADMIN_PW="$(rnd 14)Aa1!"; export LMS_ADMIN_PW
  $C run --rm --no-deps -e LMS_ADMIN_PW app python scripts/seed_permissions.py --with-admin --admin-username admin --admin-password-env LMS_ADMIN_PW >/dev/null \
    || die "Could not create the roles and the first administrator."
  ok "tables, roles and user 'admin'"

  say "6/8 Starting it"
  $C up -d --no-build >/dev/null 2>&1 || die "Could not start the containers."
  local i; for i in $(seq 1 45); do curl -fsS "http://127.0.0.1:$port/health/ready" >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS "http://127.0.0.1:$port/health/ready" >/dev/null 2>&1 || { $C logs --tail=40 app; die "It did not become healthy."; }
  ok "healthy on port $port"
  if [ "${DEMO:-0}" = 1 ]; then
    say "Sample data (programs, courses, staff, students, timetable)"
    $C exec -T app python scripts/seed_demo_data.py > "$dir/backups/demo-seed.log" 2>&1 || { tail -n 25 "$dir/backups/demo-seed.log"; die "Could not add the sample data (log above)."; }
    ok "added"
  fi

  say "7/8 Web address (nginx)"
  nginx_site "$name" "$domain" "$port" || die "nginx did not accept the new site."
  trap - EXIT          # the institute is complete and running; HTTPS and backups below can be done again separately
  if [ $dns_ok = 1 ]; then https "$name" || warn "HTTPS failed for now: fix the domain, then run: sites.sh https $name"
  else warn "HTTPS skipped: when $domain points to this server run: sites.sh https $name"; fi

  say "8/8 Backups"
  if [ "${DEMO:-0}" = 1 ]; then ok "none for a demo site (sample data only)"
  elif [ -f "$STORE_CONF" ]; then site_backup_remote "$name" && backup_one "$name" && verify_one "$name" || warn "Backup set-up did not finish: run sites.sh backups-setup"
  else warn "No backup account yet: run   sites.sh backups-setup   (sets up backups for every institute at once)"; fi

  printf '\n\033[1;32m%s is ready.\033[0m\n' "$title"
  printf '\n\033[1;33m%s\033[0m\n' "FIRST LOGIN - write this down and give it only to that institute's administrator (shown once):"
  printf '    address:   https://%s\n    username:  admin\n    password:  %s\n' "$domain" "$LMS_ADMIN_PW"
  printf 'They must choose a new password at first login. Then: Settings -> institute name, logo, fee and SMS settings.\n'
  unset LMS_ADMIN_PW
  if [ "${DEMO:-0}" = 1 ]; then
    printf '\nSample logins for showing it around (password Demo@12345):\n'
    sed -n '/^Sample data ready/,$p' "$dir/backups/demo-seed.log" | tail -n +2
    printf 'The admin login above is the only one with full control: keep it to yourself.\n'
  fi
  printf 'From now on every approved deploy updates it too (after Vertex).\n'
}

# A demo site to show a new institute before it signs up: "demo<name>" (address demo-<name>.<server-ip>.sslip.io),
# its own database like any institute, a "Demo site" ribbon on every page, sample data, and no backups. When they sign
# up, make their real site with "add" (it starts empty) and switch the demo off ("disable demo<name>").
add_demo() {
  local base="${1:-}" title="${2:-}"
  [ -n "$base" ] && [ -n "$title" ] || die 'Use: sites.sh add-demo <name> "<Institute name>"   e.g. sites.sh add-demo abc "ABC College of Nursing"'
  valid_name "$base" && [ ${#base} -le 16 ] || die "The short name must be 2-16 lower-case letters/digits, starting with a letter (e.g. abc)."
  local suffix; suffix="$(temp_suffix)" || die "Could not work out this server's public IP address for the demo address."
  DEMO=1 LMS_TAG_PREFIX="$base" LMS_APP_NAME="$(printf '%s' "$base" | tr '[:lower:]' '[:upper:]') LMS Demo" add "demo$base" "demo-$base.$suffix" "$title (Demo)"
}

# This server's public IPv4 as an sslip.io name: 187-127-220-153.sslip.io (any <x>.187-127-220-153.sslip.io reaches it).
temp_suffix() {
  local ip; ip="$(curl -fsS -m 5 https://api.ipify.org 2>/dev/null || true)"
  printf '%s' "$ip" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' \
    || ip="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -Ev '^(10\.|127\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' | grep -E '^[0-9.]+$' | head -1)"
  [ -n "$ip" ] || return 1
  printf '%s.sslip.io' "${ip//./-}"
}

nginx_proxy_conf() {
  cat <<CONF
# $1 -> port $2. Made by scripts/server/sites.sh; certbot adds the HTTPS part.
server {
    listen 80;
    server_name $1;
    client_max_body_size 20m;

    location ^~ /internal/ { return 404; }     # the owner console's private API: only from this server

    location / {
        proxy_pass http://127.0.0.1:$2;
        proxy_set_header Host              \$host;
        proxy_set_header X-Real-IP         \$remote_addr;
        proxy_set_header X-Forwarded-For   \$remote_addr;   # not \$proxy_add_x_forwarded_for (audit SEC-02)
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_buffer_size 32k;                             # sign-in answers carry several cookies
        proxy_buffers 8 32k;
        proxy_busy_buffers_size 64k;
    }
}
CONF
}

# ------------------------------------------------------------------ move to an official domain
# domain <name|vertex> <new-domain>: HTTPS for the new domain first (nothing changes if that fails), then the
# institute's address settings, then the old address becomes a permanent redirect to the new one. The database, files
# and backups do not change. People sign in again once on the new address.
domain() {
  need_root
  local name="${1:-}" new="${2:-}"
  [ -n "$name" ] && [ -n "$new" ] || die "Use: sites.sh domain <name|vertex> <new-domain>   e.g. sites.sh domain fims lms.fims.edu.pk"
  printf '%s' "$new" | grep -Eq '^([a-z0-9-]+\.)+[a-z]{2,}$' || die "That domain does not look right (e.g. lms.fims.edu.pk, lower-case, no https://)."
  command -v nginx >/dev/null && command -v certbot >/dev/null || die "nginx and certbot are needed."
  local dir port old conf stamp enabled=""
  stamp="$(date +%Y%m%d-%H%M%S)"
  if [ "$name" = vertex ]; then
    dir="$CODE_DIR"; port=8000
    enabled="$(grep -lE 'proxy_pass[[:space:]]+http://(127\.0\.0\.1|localhost):8000' /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf 2>/dev/null | grep -v '/lms-' | head -1)"
    [ -n "$enabled" ] || die "Could not find Vertex's nginx site (the one passing to port 8000). Send me: ls -l /etc/nginx/sites-enabled"
    old="$(awk '/server_name/ {for (i = 2; i <= NF; i++) {gsub(/;/, "", $i); if ($i != "_" && $i != "") {print $i; exit}}}' "$enabled")"
  else
    dir="$SITES_DIR/$name"; [ -f "$dir/site.env" ] || die "No institute called '$name'."
    port="$(envget LMS_PORT "$dir/compose.env")"; old="$(envget DOMAIN "$dir/site.env")"
    enabled="$(ls /etc/nginx/sites-enabled/lms-"$name".conf /etc/nginx/conf.d/lms-"$name".conf 2>/dev/null | head -1)"
    [ -n "$enabled" ] || die "Could not find the nginx site of $name."
  fi
  [ -n "$old" ] && [ "$old" != "$new" ] || die "$name already uses $new (or its current address is unknown)."
  local ip_dns ips; ip_dns="$(getent ahostsv4 "$new" | awk '{print $1; exit}')"; ips="$(hostname -I 2>/dev/null) $(curl -fsS -m 5 https://api.ipify.org 2>/dev/null || true)"
  { [ -n "$ip_dns" ] && printf ' %s ' "$ips" | grep -q " $ip_dns "; } \
    || die "$new does not point to this server yet (it points to ${ip_dns:-nothing}). Add the A record at the domain's registrar, wait, and try again. Nothing was changed."
  confirm "Move '$name' from https://$old to https://$new:
  - HTTPS certificate for $new first (if that fails, nothing changes)
  - the institute's address becomes https://$new and https://$old redirects there (old links keep working)
  - its database, files and backups do not change; people sign in again once on the new address"

  local env="$dir/.env" saved="$dir/backups/domain-change-$stamp"
  mkdir -p "$saved"; chmod 700 "$saved"
  cp -p "$env" "$saved/env"; cp -pL "$enabled" "$saved/nginx-site.conf"
  local avail="/etc/nginx/conf.d"; [ -d /etc/nginx/sites-available ] && avail="/etc/nginx/sites-available"
  local newconf="$avail/lms-$name-$(printf '%s' "$new" | tr . -).conf" redir="$avail/lms-$name-old.conf"
  link_conf() { [ -d /etc/nginx/sites-enabled ] && ln -sf "$1" "/etc/nginx/sites-enabled/$(basename "$1")"; return 0; }
  unlink_conf() { rm -f "$1" "/etc/nginx/sites-enabled/$(basename "$1")"; }
  reload() { nginx -t >/dev/null 2>&1 && systemctl reload nginx; }

  say "1/3 HTTPS for $new (the old address keeps working meanwhile)"
  nginx_proxy_conf "$new" "$port" > "$newconf"; link_conf "$newconf"
  reload || { unlink_conf "$newconf"; reload; die "nginx did not accept the new address. Nothing was changed."; }
  local email; email="$(envget VAPID_SUBJECT "$CODE_DIR/.env" | sed 's/^mailto://')"
  [ -n "$email" ] || { printf 'E-mail for certificate expiry notices: '; read -r email; }
  certbot --nginx -d "$new" --non-interactive --agree-tos -m "$email" --redirect >/dev/null 2>&1 \
    || { unlink_conf "$newconf"; reload; die "certbot could not get a certificate for $new. Nothing was changed (see /var/log/letsencrypt/letsencrypt.log)."; }
  ok "https://$new works (same institute)"

  say "2/3 The institute's own address setting"
  V="https://$new"; setkey "$env" PUBLIC_URL V; setkey "$env" CORS_ORIGINS V
  local C; if [ "$name" = vertex ]; then C="docker compose -f $CODE_DIR/docker-compose.prod.yml"; else C="$(site_compose "$name")"; fi
  ( cd "$CODE_DIR" && $C up -d --no-build --force-recreate app worker sms >/dev/null 2>&1 )
  local i; for i in $(seq 1 45); do curl -fsS "http://127.0.0.1:$port/health/ready" >/dev/null 2>&1 && break; sleep 2; done
  if ! curl -fsS "http://127.0.0.1:$port/health/ready" >/dev/null 2>&1; then
    cp -p "$saved/env" "$env"; ( cd "$CODE_DIR" && $C up -d --no-build --force-recreate app worker sms >/dev/null 2>&1 )
    unlink_conf "$newconf"; reload
    die "The app did not come back with the new address, so the old settings were put back. Both addresses were left as before."
  fi
  if [ "$name" != vertex ]; then
    V="$new"; setkey "$dir/site.env" DOMAIN V
    V="$(envget OLD_DOMAINS "$dir/site.env") $old"; V="${V# }"; setkey "$dir/site.env" OLD_DOMAINS V
  fi
  ok "the institute now uses https://$new"

  say "3/3 https://$old -> https://$new"
  {
    echo "# Old address of \"$name\": a permanent redirect to its official domain. Made by scripts/server/sites.sh domain."
    echo "server { listen 80; server_name $old; return 301 https://$new\$request_uri; }"
    if [ -f "/etc/letsencrypt/live/$old/fullchain.pem" ]; then
      echo "server { listen 443 ssl; server_name $old; ssl_certificate /etc/letsencrypt/live/$old/fullchain.pem; ssl_certificate_key /etc/letsencrypt/live/$old/privkey.pem; return 301 https://$new\$request_uri; }"
    fi
  } > "$redir"
  # the old site stops serving the old address (its copy is in $saved); the redirect takes over
  if [ -L "$enabled" ] || [ "${enabled#/etc/nginx/sites-enabled/}" != "$enabled" ]; then mv "$enabled" "$saved/nginx-site-enabled-entry"
  else mv "$enabled" "$saved/nginx-site-conf.d-file"; fi
  link_conf "$redir"
  if reload; then
    ok "old links keep working: https://$old redirects to https://$new"
  else
    unlink_conf "$redir"
    if [ -e "$saved/nginx-site-enabled-entry" ]; then mv "$saved/nginx-site-enabled-entry" "$enabled"; else mv "$saved/nginx-site-conf.d-file" "$enabled"; fi
    reload
    warn "the redirect could not be set up, so both addresses keep working as they are. Send me the output of: nginx -t"
  fi
  printf '\n\033[1;32m%s now lives at https://%s\033[0m (old settings kept in %s)\n' "$name" "$new" "$saved"
}

undo_add() {
  local name="$1"
  printf '\n\033[1;33mUndoing the half-made institute %s ...\033[0m\n' "$name" >&2
  [ -f "$SITES_DIR/$name/compose.env" ] && $(site_compose "$name") down -v >/dev/null 2>&1
  [ -n "${UNDO_NGINX:-}" ] && { rm -f "$UNDO_NGINX" "/etc/nginx/sites-enabled/lms-$name.conf"; nginx -t >/dev/null 2>&1 && systemctl reload nginx; }
  if [ -n "${UNDO_DB:-}" ]; then
    printf 'DROP DATABASE IF EXISTS %s;\nDROP ROLE IF EXISTS %s;\n' "$UNDO_DB" "$UNDO_DB" | pg_admin >/dev/null 2>&1 \
      || printf 'Could not remove database %s: remove it by hand (DROP DATABASE %s; DROP ROLE %s;)\n' "$UNDO_DB" "$UNDO_DB" "$UNDO_DB" >&2
  fi
  [ -n "${UNDO_DIR:-}" ] && rm -rf "$UNDO_DIR"
  printf 'Undone: nothing of %s is left; Vertex and the other institutes were not touched.\n' "$name" >&2
}

nginx_site() {
  local name="$1" domain="$2" port="$3" conf
  command -v nginx >/dev/null || { warn "nginx is not installed"; return 1; }
  if [ -d /etc/nginx/sites-available ]; then conf="/etc/nginx/sites-available/lms-$name.conf"; else conf="/etc/nginx/conf.d/lms-$name.conf"; fi
  cat > "$conf" <<EOF
# $domain -> institute "$name" (port $port). Made by scripts/server/sites.sh; certbot adds the HTTPS part.
server {
    listen 80;
    server_name $domain;
    client_max_body_size 20m;

    location ^~ /internal/ { return 404; }     # the owner console's private API: only from this server

    location / {
        proxy_pass http://127.0.0.1:$port;
        proxy_set_header Host              \$host;
        proxy_set_header X-Real-IP         \$remote_addr;
        proxy_set_header X-Forwarded-For   \$remote_addr;   # not \$proxy_add_x_forwarded_for (audit SEC-02)
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_buffer_size 32k;                             # sign-in answers carry several cookies
        proxy_buffers 8 32k;
        proxy_busy_buffers_size 64k;
    }
}
EOF
  UNDO_NGINX="$conf"
  [ -d /etc/nginx/sites-enabled ] && ln -sf "$conf" "/etc/nginx/sites-enabled/lms-$name.conf"
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx && ok "nginx: $domain -> port $port"; return 0; fi
  rm -f "$conf" "/etc/nginx/sites-enabled/lms-$name.conf"; UNDO_NGINX=""
  nginx -t; return 1
}

https() {
  need_root
  local name="${1:-}"; [ -f "$SITES_DIR/$name/site.env" ] || { warn "No institute called '$name'."; return 1; }
  local domain; domain="$(envget DOMAIN "$SITES_DIR/$name/site.env")"
  command -v certbot >/dev/null || { warn "certbot is not installed (apt install certbot python3-certbot-nginx)"; return 1; }
  local email; email="$(envget VAPID_SUBJECT "$CODE_DIR/.env" | sed 's/^mailto://')"
  [ -n "$email" ] || { printf 'E-mail for certificate expiry notices: '; read -r email; }
  certbot --nginx -d "$domain" --non-interactive --agree-tos -m "$email" --redirect >/dev/null 2>&1 \
    || { warn "certbot could not get a certificate for $domain (does it point to this server?)"; return 1; }
  ok "HTTPS for https://$domain (renews by itself)"
}

disable() {
  need_root; local name="${1:-}"; [ -f "$SITES_DIR/$name/site.env" ] || die "No institute called '$name'."
  confirm "Stop $name? Its data, files and backups are kept; deploys skip it until 'enable'."
  $(site_compose "$name") stop >/dev/null 2>&1
  V=0; setkey "$SITES_DIR/$name/site.env" ENABLED V; ok "$name is switched off"
}
enable() {
  need_root; local name="${1:-}"; [ -f "$SITES_DIR/$name/site.env" ] || die "No institute called '$name'."
  V=1; setkey "$SITES_DIR/$name/site.env" ENABLED V
  bash "$CODE_DIR/scripts/deploy.sh" --site "$name" && ok "$name is running the current version again"
}

# ------------------------------------------------------------------ backups
backups_setup() {
  need_root
  mkdir -p "$RCLONE_DIR" "$SITES_DIR"; chmod 700 "$RCLONE_DIR"
  if [ -f "$STORE_CONF" ] && rclone_run lsd "$(envget BASE "$STORE_CONF" | cut -d: -f1):" >/dev/null 2>&1; then
    ok "the backup account is already connected ($(envget PROVIDER "$STORE_CONF"))"
  else
    printf '\nWhere should the backups go?\n  1) Backblaze B2 (recommended: reliable, about $6 per TB a month)\n  2) Google Drive (free 15 GB; use a Google account only for backups)\nChoose 1 or 2: '
    local c; read -r c
    case "$c" in
      1) connect_b2 lmsstore
         printf 'PROVIDER=b2\nBASE=lmsstore:%s\n' "$B2_BUCKET" > "$STORE_CONF" ;;
      2) printf '\nOn your Windows PC: download rclone from https://rclone.org/downloads/ , unzip, open PowerShell in that folder and run:\n    .\\rclone.exe authorize "drive"\nSign in with the BACKUP Google account and copy the text between ---> and <---.\nPaste it here (not shown): '
         local token; read -rs token; echo
         case "$token" in *access_token*refresh_token*) ;; *) die "That does not look like the token. Nothing was changed.";; esac
         printf 'scope=drive\ntoken=%s\n' "$token" | rc_section lmsstore drive || die "Could not save the Google Drive connection."
         unset token
         rclone_run lsd lmsstore: >/dev/null 2>&1 || { rclone_run config delete lmsstore >/dev/null 2>&1; die "Google Drive did not accept the token. Nothing was kept."; }
         printf 'PROVIDER=drive\nBASE=lmsstore:LMS-backups\n' > "$STORE_CONF" ;;
      *) die "Nothing was changed." ;;
    esac
    chmod 600 "$STORE_CONF"; ok "backup account connected"
  fi
  local name
  for name in $(all_names); do
    say "Backups for $name"
    site_backup_remote "$name" && backup_one "$name" && verify_one "$name" || warn "$name: backup set-up did not finish (see $(site_dir "$name")/backups/backup.log)"
  done
  local tz; tz="$(timedatectl show -p Timezone --value 2>/dev/null || echo Etc/UTC)"
  case "$tz" in Asia/Karachi|Etc/UTC|UTC) ;; *) warn "server time zone is $tz: check the time in 'crontab -l'";; esac
  # one nightly job for every institute (it replaces the older Vertex-only line, so nothing runs twice), plus the
  # monthly restore test and the per-minute Backups-page requests
  schedule && ok "nightly backups of every institute at 2:30 AM Pakistan time; restore test on the 1st of each month"
}

# Ask for a Backblaze B2 key and bucket and save them as rclone remote $1 (checked before anything else changes).
connect_b2() {
  local rname="$1" kid key
  printf '\nFrom Backblaze (Application Keys): \nB2 keyID: '; read -r kid
  printf 'B2 applicationKey (not shown while you paste): '; read -rs key; echo
  printf 'Bucket name (exactly as created in Backblaze): '; read -r B2_BUCKET
  printf '%s' "$B2_BUCKET" | grep -Eq '^[a-z0-9][a-z0-9-]{4,48}[a-z0-9]$' || die "That bucket name does not look right (lower-case letters, digits and -). Nothing was changed."
  printf 'account=%s\nkey=%s\nhard_delete=true\n' "$kid" "$key" | rc_section "$rname" b2 || die "Could not save the B2 connection."
  unset key
  rclone_run mkdir "$rname:$B2_BUCKET" >/dev/null 2>&1 || true
  if ! rclone_run lsd "$rname:$B2_BUCKET" >/dev/null 2>&1; then
    rc_delete "$rname"
    die "B2 did not accept the key or the bucket name (check the key has Read and Write access to that bucket). Nothing was kept."
  fi
  ok "Backblaze B2 bucket $B2_BUCKET connected"
}
rc_delete() {
  NAME="$1" F="$RCLONE_DIR/rclone.conf" python3 -c '
import configparser, os
f = os.environ["F"]; c = configparser.RawConfigParser(); c.optionxform = str; c.read(f)
if c.remove_section(os.environ["NAME"]):
    with open(f, "w") as fh:
        c.write(fh)
'
}

# Move every institute's backups to Backblaze B2. Each institute keeps its encrypted folder and its two passwords:
# only where the folder lives changes. The copies already on the old account stay there (delete them later by hand).
backups_switch() {
  need_root
  [ -f "$STORE_CONF" ] || die "No backup account yet: run sites.sh backups-setup."
  local old_base; old_base="$(envget BASE "$STORE_CONF")"
  [ "$(envget PROVIDER "$STORE_CONF")" = b2 ] && die "Backups already go to Backblaze B2 ($old_base)."
  confirm "Move the backups of every institute from $old_base to Backblaze B2.
Encryption and the two backup passwords of each institute stay the same; nothing new to write down.
The copies already on the old account are left there."
  connect_b2 lmsb2
  local new_base="lmsb2:$B2_BUCKET"
  cp -p "$RCLONE_DIR/rclone.conf" "$RCLONE_DIR/rclone.conf.before-b2-$(date +%Y%m%d-%H%M%S)"
  OLD="$old_base/" NEW="$new_base/" F="$RCLONE_DIR/rclone.conf" python3 -c '
import configparser, os
f, old, new = os.environ["F"], os.environ["OLD"], os.environ["NEW"]
c = configparser.RawConfigParser(); c.optionxform = str; c.read(f)
moved = []
for s in c.sections():
    if c.get(s, "type", fallback="") == "crypt" and c.get(s, "remote", fallback="").startswith(old):
        c.set(s, "remote", new + c.get(s, "remote")[len(old):]); moved.append(s)
with open(f, "w") as fh:
    c.write(fh)
print(" ".join(moved))
' > /tmp/lms-moved
  printf 'PROVIDER=b2\nBASE=%s\n' "$new_base" > "$STORE_CONF"; chmod 600 "$STORE_CONF"
  ok "moved to B2: $(cat /tmp/lms-moved)"; rm -f /tmp/lms-moved
  local name
  for name in $(all_names); do
    say "First backup of $name on B2"
    backup_one "$name" && verify_one "$name" || warn "$name: see $(site_dir "$name")/backups/backup.log"
  done
  rc_delete "${old_base%%:*}" && ok "the old connection (${old_base%%:*}) was removed from this server"
}

# The encrypted folder for one institute: <backup account>/<name>, with its own two passwords (shown once).
site_backup_remote() {
  local name="$1" dir remote base
  dir="$(site_dir "$name")"; base="$(envget BASE "$STORE_CONF")"
  remote="$(envget BACKUP_REMOTE "$dir/.env")"
  if [ "$name" = vertex ] && [ -z "$remote" ] && rclone_run listremotes 2>/dev/null | grep -qx "vistbackup:"; then
    ok "Vertex keeps its existing encrypted Google Drive backup (vistbackup:)"; return 0
  fi
  [ -n "$remote" ] || remote="lmsbk-$name:"
  if rclone_run listremotes 2>/dev/null | grep -qx "${remote%%:*}:"; then ok "$name: encrypted folder already set up"; return 0; fi
  local p1 p2; p1="$(rnd 32)"; p2="$(rnd 32)"
  local o1 o2; o1="$(obscure "$p1")"; o2="$(obscure "$p2")"
  [ -n "$o1" ] && [ -n "$o2" ] || { warn "could not set up encryption for $name"; return 1; }
  printf 'remote=%s/%s\nfilename_encryption=standard\ndirectory_name_encryption=true\npassword=%s\npassword2=%s\n' "$base" "$name" "$o1" "$o2" \
    | rc_section "${remote%%:*}" crypt || { warn "could not set up encryption for $name"; return 1; }
  if [ "$name" = vertex ]; then cp -p "$dir/.env" "$dir/backups/env-before-backup-remote-$(date +%Y%m%d-%H%M%S)" 2>/dev/null; fi
  rclone_run mkdir "$remote" >/dev/null 2>&1 || true          # the institute's (empty) folder on the remote
  V="$remote"; setkey "$dir/.env" BACKUP_REMOTE V
  printf '\n\033[1;33m%s\033[0m\n' "WRITE DOWN the backup passwords of '$name' NOW and keep them OFF this server (password manager / office safe)."
  printf 'Without them its backups CANNOT be opened, not even by you. Shown only this once.\n\n    %s backup password 1:  %s\n    %s backup password 2:  %s\n\n' "$name" "$p1" "$name" "$p2"
  unset p1 p2
  local w=""; while [ "$w" != "WROTE" ]; do printf 'Type WROTE when you have written both down: '; read -r w; done
  clear 2>/dev/null || true
  ok "$name: encrypted folder $base/$name"
}
backup_one() { local d; d="$(site_dir "$1")"; LMS_SITE_DIR="$d" bash "$CODE_DIR/scripts/server/backup.sh" run; }
verify_one() { local d; d="$(site_dir "$1")"; LMS_SITE_DIR="$d" bash "$CODE_DIR/scripts/server/backup.sh" verify; }
backup_all() {
  exec 8>"/tmp/lms-backup-all.lock"; flock -n 8 || { echo "another backup-all is running"; exit 0; }
  local name failed=""
  for name in $(all_names); do
    [ "$name" != vertex ] && grep -qx 'ENABLED=0\|DEMO=1' "$SITES_DIR/$name/site.env" && continue     # demo sites: sample data, no backups
    backup_one "$name" || failed="$failed $name"
  done
  [ -z "$failed" ] || { echo "backup failed for:$failed" >&2; exit 1; }
}

# ------------------------------------------------------------------ requests from the admin panel (every minute)
# The owner console (app/licence/console_ops.py) puts requests in each institute's server_jobs table: BACKUP_NOW, VERIFY,
# EXPORT_FULL (one ZIP: database + uploaded files + restore guide). EXPORT_DB / EXPORT_FILES are the older separate
# downloads. The web app cannot do these itself, on
# purpose. "jobs" picks them up, writes the file into the institute's own storage (exports/, which only that
# institute's app can serve, to the owner console, for one hour), and tidies expired files.
site_psql() {   # SQL on stdin against one institute's database ($1 = folder with .env); prints rows (tab-separated)
  local url; url="$(envget DATABASE_URL_SYNC "$1/.env" | sed 's#^postgresql+psycopg://#postgresql://#')"
  [ -n "$url" ] || return 1
  docker run --rm -i -e PGURL="$url" "$PG_IMAGE" sh -c 'psql "$PGURL" -v ON_ERROR_STOP=1 -qtA -F "|"'
}
job_done() {    # job_done DIR ID STATUS DETAIL [FILE BYTES]
  local f="${5:-}" b="${6:-}"
  printf "UPDATE server_jobs SET status = '%s', finished_at = now(), updated_at = now(), detail = \$d\$%s\$d\$%s WHERE id = '%s';\n" \
    "$3" "${4//\$d\$/}" "${f:+, file_name = '$f', file_bytes = $b, expires_at = now() + interval '1 hour'}" "$2" | site_psql "$1" >/dev/null
}
jobs_one() {
  local dir="$1" health="${2:-}" exports="$1/var/storage/exports" row id kind name url need free
  # one database call a minute when there is nothing to do (each call is a short-lived container): tidy up, say
  # "the helper is alive" for the owner console, count waiting requests, and leave the server's health for it (never fails the call: before that table exists it is skipped). Fails quietly before the
  # Backups migration.
  local tidy pending sql
  sql="$(cat <<'SQL'
UPDATE server_jobs SET status = 'EXPIRED', updated_at = now() WHERE status = 'DONE' AND expires_at < now() RETURNING 'X', file_name;
UPDATE server_jobs SET status = 'FAILED', detail = 'took too long', updated_at = now() WHERE status = 'RUNNING' AND started_at < now() - interval '3 hours';
INSERT INTO service_heartbeats (name, last_seen_at, detail) VALUES ('server-jobs', now(), 'sites.sh jobs') ON CONFLICT (name) DO UPDATE SET last_seen_at = now();
SELECT 'P', count(*) FROM server_jobs WHERE status = 'PENDING';
SQL
)"
  if [ -n "$health" ]; then
    sql="$sql
DO \$do\$ BEGIN
  IF to_regclass('public.server_health') IS NOT NULL THEN
    INSERT INTO server_health (name, taken_at, data) VALUES ('latest', now(), \$hj\$${health}\$hj\$::jsonb)
      ON CONFLICT (name) DO UPDATE SET taken_at = now(), data = EXCLUDED.data;
  END IF;
EXCEPTION WHEN others THEN NULL;
END \$do\$;"
  fi
  tidy="$(printf '%s\n' "$sql" | site_psql "$dir" 2>/dev/null)" || return 0
  mkdir -p "$exports"; chown 1000:1000 "$exports"; chmod 750 "$exports"
  printf '%s\n' "$tidy" | while IFS='|' read -r tag f; do [ "$tag" = X ] && [ -n "$f" ] && rm -f "$exports/$f"; done
  find "$exports" -maxdepth 1 -type f -mmin +75 -delete 2>/dev/null           # a download is kept 1 hour; anything left over
  pending="$(printf '%s\n' "$tidy" | sed -n 's/^P|//p')"
  [ "${pending:-0}" -gt 0 ] 2>/dev/null || return 0
  while :; do
    row="$(echo "UPDATE server_jobs SET status = 'RUNNING', started_at = now(), updated_at = now() WHERE id = (SELECT id FROM server_jobs WHERE status = 'PENDING' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, kind;" | site_psql "$dir" 2>/dev/null | head -1)"
    [ -n "$row" ] || break
    id="${row%%|*}"; kind="${row#*|}"
    printf '%s  %s: %s %s\n' "$(date '+%F %T')" "$(basename "$dir")" "$kind" "$id"
    case "$kind" in
      BACKUP_NOW)
        if BACKUP_KIND=MANUAL LMS_SITE_DIR="$dir" bash "$CODE_DIR/scripts/server/backup.sh" run >/dev/null 2>&1; then job_done "$dir" "$id" DONE "Backup finished."
        else job_done "$dir" "$id" FAILED "The backup failed: see the backup history below."; fi ;;
      VERIFY)                                                       # asked for from the owner console
        if LMS_SITE_DIR="$dir" bash "$CODE_DIR/scripts/server/backup.sh" verify >/dev/null 2>&1; then job_done "$dir" "$id" DONE "Restore test passed."
        else job_done "$dir" "$id" FAILED "The restore test failed: see the backup history."; fi ;;
      EXPORT_DB)
        name="database-$(date +%Y%m%d-%H%M)-${id:0:8}.dump"
        url="$(envget DATABASE_URL_SYNC "$dir/.env" | sed 's#^postgresql+psycopg://#postgresql://#')"
        if docker run --rm -e PGURL="$url" -v "$exports:/out" "$PG_IMAGE" sh -c 'pg_dump --format=custom --no-owner "$PGURL" -f /out/'"$name" \
           && docker run --rm -v "$exports:/out" "$PG_IMAGE" sh -c 'pg_restore --list /out/'"$name"' >/dev/null'; then
          chown 1000:1000 "$exports/$name"; chmod 640 "$exports/$name"
          job_done "$dir" "$id" DONE "Ready." "$name" "$(stat -c %s "$exports/$name")"
        else rm -f "$exports/$name"; job_done "$dir" "$id" FAILED "The database copy could not be made."; fi ;;
      EXPORT_FILES)
        name="files-$(date +%Y%m%d-%H%M)-${id:0:8}.zip"
        need="$(du -sb --exclude=exports "$dir/var/storage" | cut -f1)"; free="$(df -B1 --output=avail "$exports" | tail -1)"
        if [ "$free" -lt $((need + need / 5 + 1073741824)) ]; then job_done "$dir" "$id" FAILED "Not enough free disk space on the server for the ZIP."; continue; fi
        if SRC="$dir/var/storage" OUT="$exports/$name" python3 - <<'PY'
import os, zipfile
src, out = os.environ["SRC"], os.environ["OUT"]
packed = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".zip", ".gz", ".mp4", ".docx", ".xlsx", ".pptx"}
with zipfile.ZipFile(out + ".part", "w", allowZip64=True) as z:
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if rel == "exports" or rel.startswith("exports" + os.sep):
            continue
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, src),
                    compress_type=zipfile.ZIP_STORED if os.path.splitext(f)[1].lower() in packed else zipfile.ZIP_DEFLATED)
os.rename(out + ".part", out)
PY
        then chown 1000:1000 "$exports/$name"; chmod 640 "$exports/$name"; job_done "$dir" "$id" DONE "Ready." "$name" "$(stat -c %s "$exports/$name")"
        else rm -f "$exports/$name" "$exports/$name.part"; job_done "$dir" "$id" FAILED "The ZIP could not be made."; fi ;;
      EXPORT_FULL)                                                  # the owner console's complete package
        local inst stamp tmpdb
        inst="$(basename "$dir")"; [ "$dir" = "$CODE_DIR" ] && inst=vertex
        stamp="$(date +%Y%m%d-%H%M)"; name="$inst-complete-$stamp-${id:0:8}.zip"; tmpdb="db-$stamp-${id:0:8}.dump"
        need="$(du -sb --exclude=exports "$dir/var/storage" | cut -f1)"; free="$(df -B1 --output=avail "$exports" | tail -1)"
        if [ "$free" -lt $((need * 2 + 1073741824)) ]; then job_done "$dir" "$id" FAILED "Not enough free disk space on the server for the package."; continue; fi
        url="$(envget DATABASE_URL_SYNC "$dir/.env" | sed 's#^postgresql+psycopg://#postgresql://#')"
        if docker run --rm -e PGURL="$url" -v "$exports:/out" "$PG_IMAGE" sh -c 'pg_dump --format=custom --no-owner "$PGURL" -f /out/'"$tmpdb" \
           && docker run --rm -v "$exports:/out" "$PG_IMAGE" sh -c 'pg_restore --list /out/'"$tmpdb"' >/dev/null' \
           && SRC="$dir/var/storage" DB="$exports/$tmpdb" OUT="$exports/$name" INST="$inst" VERSION="$(envget LMS_IMAGE "$(site_pin_file "$inst")")" python3 - <<'PY'
import os, zipfile
from datetime import datetime, timezone
src, dbf, out, inst = os.environ["SRC"], os.environ["DB"], os.environ["OUT"], os.environ["INST"]
packed = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".zip", ".gz", ".mp4", ".docx", ".xlsx", ".pptx", ".dump"}
guide = f"""COMPLETE COPY OF '{inst}'  -  made {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC  -  version {os.environ.get('VERSION') or 'latest'}

database/{inst}.dump   the whole database (PostgreSQL custom format, made with pg_dump)
files/                 every uploaded file (photos, documents, receipts), as the portal keeps them

THIS FILE HOLDS EVERYONE'S DATA (names, CNICs, phone numbers, fees, results). Keep it on an encrypted drive
(BitLocker) and never send it by WhatsApp, e-mail or a shared drive.

TO RESTORE (on a server with the portal installed, see docs/multi-institute.md):
  1. Make an empty database and user for the institute (sites.sh add does this for a new institute).
  2. pg_restore --no-owner --clean --if-exists -d <that database's address, from its .env> database/{inst}.dump
  3. Copy everything in files/ into the institute's var/storage/ folder (owned by uid 1000).
  4. Start the institute and run the migrations (scripts/deploy.sh --site <name>): a newer version updates the
     database by itself.
Or just look inside: pgAdmin -> Restore (into a new, empty database) opens the .dump.
"""
with zipfile.ZipFile(out + ".part", "w", allowZip64=True) as z:
    z.writestr("RESTORE.txt", guide)
    z.write(dbf, f"database/{inst}.dump", compress_type=zipfile.ZIP_DEFLATED)
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if rel == "exports" or rel.startswith("exports" + os.sep):
            continue
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.join("files", os.path.relpath(p, src)),
                    compress_type=zipfile.ZIP_STORED if os.path.splitext(f)[1].lower() in packed else zipfile.ZIP_DEFLATED)
os.rename(out + ".part", out)
PY
        then rm -f "$exports/$tmpdb"; chown 1000:1000 "$exports/$name"; chmod 640 "$exports/$name"
          job_done "$dir" "$id" DONE "Ready." "$name" "$(stat -c %s "$exports/$name")"
        else rm -f "$exports/$tmpdb" "$exports/$name" "$exports/$name.part"; job_done "$dir" "$id" FAILED "The package could not be made."; fi ;;
      *) job_done "$dir" "$id" FAILED "Unknown request." ;;
    esac
  done
}
site_pin_file() { if [ "$1" = vertex ]; then echo "$CODE_DIR/.env"; else echo "$SITES_DIR/$1/compose.env"; fi; }
# The server's health for every institute (scripts/server/health.py): each gets the shared server and its own site;
# vertex (the owner) gets every institute. Printed as "<name><TAB><json>" lines.
health_all() {
  local name dir port domain enabled first=1 cfg
  cfg='{"sites":['
  for name in $(all_names); do
    dir="$(site_dir "$name")"
    if [ "$name" = vertex ]; then port=8000; domain="$(envget PUBLIC_URL "$dir/.env" | sed -E 's#^https?://##; s#/.*$##')"; enabled=true
    else port="$(envget LMS_PORT "$dir/compose.env")"; domain="$(envget DOMAIN "$dir/site.env")"
      enabled=true; grep -qx 'ENABLED=0' "$dir/site.env" && enabled=false; fi
    [ "$first" = 1 ] || cfg="$cfg,"; first=0
    cfg="$cfg{\"name\":\"$name\",\"dir\":\"$dir\",\"port\":${port:-0},\"domain\":\"$domain\",\"enabled\":$enabled}"
  done
  cfg="$cfg],\"state\":\"$SITES_DIR/.health-state.json\",\"cache\":\"$SITES_DIR/.health-cache.json\"}"
  printf '%s' "$cfg" | timeout 100 python3 "$CODE_DIR/scripts/server/health.py" 2>/dev/null
}
jobs_all() {
  exec 7>"/tmp/lms-jobs.lock"; flock -n 7 || exit 0
  local name health
  mkdir -p "$SITES_DIR"
  health="$(health_all || true)"
  for name in $(all_names); do
    [ "$name" != vertex ] && grep -qx 'ENABLED=0' "$SITES_DIR/$name/site.env" && continue
    jobs_one "$(site_dir "$name")" "$(printf '%s\n' "$health" | awk -F '\t' -v n="$name" '$1 == n { print $2; exit }')"
  done
  portals_list
  rollout_requests
  console_if_stale
  proxy_buffers
}
# A sign-in answer carries the access cookie (every permission of the account) plus the refresh, language and
# "remember this device" cookies: for an administrator that is close to 4 KB of headers, nginx's usual buffer, and over it
# nginx answers 502 although the code was right. One file for every site on this server raises it; nginx is reloaded only
# when its test passes, and the file is taken out again if not (e.g. the server already sets these itself).
PROXY_BUFFERS_CONF=/etc/nginx/conf.d/vist-proxy-buffers.conf
proxy_buffers() {
  command -v nginx >/dev/null || return 0
  [ -d /etc/nginx/conf.d ] || return 0
  local want
  want="# Made by scripts/server/sites.sh: room for sign-in answers with several cookies (else nginx answers 502).
proxy_buffer_size 32k;
proxy_buffers 8 32k;
proxy_busy_buffers_size 64k;"
  [ -f "$PROXY_BUFFERS_CONF" ] && [ "$(cat "$PROXY_BUFFERS_CONF")" = "$want" ] && return 0
  [ -f "$PROXY_BUFFERS_CONF.refused" ] && return 0           # tried once and nginx refused it: don't try every minute
  printf '%s\n' "$want" > "$PROXY_BUFFERS_CONF"
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx && echo "$(date '+%F %T')  nginx: bigger buffers for sign-in answers"
  else rm -f "$PROXY_BUFFERS_CONF"; touch "$PROXY_BUFFERS_CONF.refused"
    echo "$(date '+%F %T')  nginx refused $PROXY_BUFFERS_CONF (left out). Send me the output of: nginx -t" >&2; fi
}
# The owner console runs the image "vist-lms:latest". A deploy builds a new one, but the deploy may not run as root and
# then cannot restart the console: this every-minute job (root) does it, once the console's image is not the newest, or
# when the console is not running at all. At most one try every 10 minutes, so a broken console is not restarted in a loop.
console_if_stale() {
  [ -f "$CONSOLE_DIR/console.env" ] || return 0
  local want have cid stamp="/tmp/lms-console-restart.stamp"
  want="$(docker image inspect -f '{{.Id}}' vist-lms:latest 2>/dev/null)" || return 0
  cid="$($(console_compose) ps -q console 2>/dev/null | head -1)"
  [ -n "$cid" ] && have="$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null)" || have=""
  [ -n "$want" ] && [ "$want" != "$have" ] || return 0
  [ -f "$stamp" ] && [ $(( $(date +%s) - $(stat -c %Y "$stamp") )) -lt 600 ] && return 0
  touch "$stamp"
  if console_restart; then echo "$(date '+%F %T')  owner console restarted with the newest version"
  else echo "$(date '+%F %T')  owner console did not come back after a restart: $(console_compose) logs" >&2; fi
}
# Safe updates: the owner console's requests (approve, roll back, hold) are carried out in the background, so a
# long rollout never holds up the Backups-page requests above (scripts/server/rollout.sh has its own lock).
rollout_requests() {
  local dir="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}"
  ls "$dir"/requests/*.req >/dev/null 2>&1 || return 0
  setsid nohup bash "$CODE_DIR/scripts/server/rollout.sh" requests >/dev/null 2>&1 < /dev/null &
}
early() {
  local name="$1" v
  valid_name "$name" && [ -f "$SITES_DIR/$name/site.env" ] || die "Use: sites.sh early <name> on|off (not vertex)"
  case "$2" in on) v=1 ;; off) v=0 ;; *) die "Use: sites.sh early <name> on|off" ;; esac
  sed -i '/^EARLY=/d' "$SITES_DIR/$name/site.env" && printf 'EARLY=%s\n' "$v" >> "$SITES_DIR/$name/site.env"
  ok "$name: $([ "$v" = 1 ] && echo "gets each update first, before your approval" || echo "gets updates with everyone else")"
}
verify_all() {
  local name
  for name in $(all_names); do
    [ "$name" != vertex ] && grep -qx 'ENABLED=0\|DEMO=1' "$SITES_DIR/$name/site.env" && continue
    verify_one "$name" || true
  done
}

# The server's scheduled jobs, installed or refreshed (safe to repeat; run by every deploy):
#   every minute       requests from the admin panel (sites.sh jobs)
#   2:30 AM PKT        nightly backup of every institute (only once a backup account is set up)
#   3:15 AM PKT, 1st   monthly restore test of every institute's newest backup
schedule() {
  [ "$(id -u)" = "0" ] || return 0
  local tz pk nightly jobs verify have_backups=0
  tz="$(timedatectl show -p Timezone --value 2>/dev/null || echo Etc/UTC)"
  if [ "$tz" = "Asia/Karachi" ]; then nightly="30 2 * * *"; verify="15 3 1 * *"; else nightly="30 21 * * *"; verify="15 22 1 * *"; fi
  { [ -f "$STORE_CONF" ] || grep -qs '^\[vistbackup\]' "$RCLONE_DIR/rclone.conf"; } && have_backups=1
  pk="bash $CODE_DIR/scripts/server/sites.sh"
  jobs="* * * * * $pk jobs >> /var/log/lms-jobs.log 2>&1"
  local cur; cur="$(crontab -l 2>/dev/null | grep -v "sites.sh jobs" | grep -v "sites.sh verify-all" | grep -v "sites.sh console-backup")"
  if [ "$have_backups" = 1 ]; then
    cur="$(printf '%s\n' "$cur" | grep -v "scripts/server/backup.sh" | grep -v "sites.sh backup-all")"
    cur="$cur
$nightly $pk backup-all >/dev/null 2>&1
$verify $pk verify-all >/dev/null 2>&1"
  fi
  [ -f "${LMS_CONSOLE_DIR:-/opt/lms-console}/console.env" ] && cur="$cur
15 2 * * * $pk console-backup >/dev/null 2>&1"
  printf '%s\n%s\n' "$cur" "$jobs" | sed '/^$/d' | crontab -
}


# ------------------------------------------------------------------ the owner console (docs/owner-console.md)
CONSOLE_DIR="${LMS_CONSOLE_DIR:-/opt/lms-console}"
CONSOLE_PORT=8090
console_compose() { echo "docker compose -p lms-console -f $CODE_DIR/docker-compose.console.yml --env-file $CONSOLE_DIR/compose.env"; }
in_image() { docker run --rm -i vist-lms:latest "$@"; }

# Keep /internal/ (the console's private API) off the internet in one nginx site file: a "return 404" before every "location / {".
block_internal() {
  local conf="$1" bak
  [ -f "$conf" ] || return 0
  grep -q 'location \^~ /internal/' "$conf" && return 0
  bak="$(mktemp)"; cp -p "$conf" "$bak"
  F="$conf" python3 - <<'PY'
import os, re
f = os.environ["F"]
s = open(f).read()
s = re.sub(r"(\n(\s*)location / \{)", r"\n\2location ^~ /internal/ { return 404; }     # the owner console's private API: only from this server\n\1", s)
open(f, "w").write(s)
PY
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx; ok "nginx: /internal/ refused from the internet ($(basename "$conf"))"
  else cp -p "$bak" "$conf"; warn "nginx did not accept the change to $conf; left as it was (the key still protects it)"; fi
  rm -f "$bak"
}
site_nginx_conf() {    # the nginx site file of one institute
  if [ "$1" = vertex ]; then
    grep -lE 'proxy_pass[[:space:]]+http://(127\.0\.0\.1|localhost):8000' /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf 2>/dev/null | grep -v '/lms-' | head -1 | xargs -r readlink -f
  else ls /etc/nginx/sites-enabled/lms-"$1".conf /etc/nginx/conf.d/lms-"$1".conf 2>/dev/null | head -1 | xargs -r readlink -f; fi
}

# The key the owner console uses for one institute: a new random one in its .env, /internal/ refused from the internet,
# its web app restarted to read it, and checked. Sets LINK_TOKEN and LINK_PORT. No questions asked (callers ask).
link_core() {
  local name="$1" dir envf
  if [ "$name" = vertex ]; then dir="$CODE_DIR"; LINK_PORT=8000
  else [ -f "$SITES_DIR/$name/site.env" ] || die "No institute called '$name'."; dir="$SITES_DIR/$name"; LINK_PORT="$(envget LMS_PORT "$dir/compose.env")"; fi
  envf="$dir/.env"; [ -f "$envf" ] || die "$envf is missing."
  local TOKEN; TOKEN="$(rnd 48)"
  setkey "$envf" CONSOLE_TOKEN TOKEN; chmod 600 "$envf"
  block_internal "$(site_nginx_conf "$name")"
  say "Restarting $name's web app"
  if [ "$name" = vertex ]; then (cd "$CODE_DIR" && docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate app) >/dev/null 2>&1
  else $(site_compose "$name") up -d --no-deps --force-recreate app >/dev/null 2>&1; fi
  local i; for i in $(seq 1 30); do curl -fsS "http://127.0.0.1:$LINK_PORT/health/ready" >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS -H "X-Console-Token: $TOKEN" "http://127.0.0.1:$LINK_PORT/internal/console/catalog" >/dev/null 2>&1 \
    || die "$name is not answering the console with the new key yet. Check: $(site_compose "$name" | sed 's/$/ ps/')"
  LINK_TOKEN="$TOKEN"
  ok "$name answers the console"
}

console_link() {
  need_root
  local name="${1:-}" dir
  [ -n "$name" ] || die "Use: sites.sh console-link <name|vertex>"
  if [ "$name" = vertex ]; then dir="$CODE_DIR"; else dir="$SITES_DIR/$name"; fi
  if [ -n "$(envget CONSOLE_TOKEN "$dir/.env" 2>/dev/null)" ]; then
    confirm "$name already has a console key. Make a new one? The console must then be given the new key (Institutes -> $name -> Customer -> New key)."
  fi
  confirm "This restarts $name's web app so it reads the key (a few seconds; people may need to reload the page)."
  link_core "$name"
  printf '\n  In the owner console: Institutes -> Add an institute\n'
  printf '    Short name        %s\n' "$name"
  printf '    Internal address  http://127.0.0.1:%s\n' "$LINK_PORT"
  printf '    Key               %s\n\n' "$LINK_TOKEN"
  printf '  The key is shown only now. Paste it into the console (never into a chat or an e-mail).\n'
  local w=""; while [ "$w" != "DONE" ]; do printf 'Type DONE when it is pasted: '; read -r w; done
  clear 2>/dev/null || true
}

# "Add from this server" in the owner console (scripts/server/rollout.sh link <name>): the same key, handed straight to
# the console in a file only the console can read (rollout/links/<name>.env, mode 600, its own user); the console adds
# the institute and deletes the file within a minute. The key is never shown.
console_link_auto() {
  need_root
  local name="${1:-}" dir="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}/links" title domain
  valid_name "$name" || die "Use: sites.sh console-link-auto <name>"
  link_core "$name"
  if [ "$name" = vertex ]; then title="$(envget INSTITUTE_NAME "$CODE_DIR/.env")"; domain="$(envget DOMAIN "$CODE_DIR/site.env" 2>/dev/null)"
  else title="$(envget TITLE "$SITES_DIR/$name/site.env")"; domain="$(envget DOMAIN "$SITES_DIR/$name/site.env")"; fi
  mkdir -p "$dir"; chown 1000:1000 "$dir"; chmod 700 "$dir"
  ( umask 077; printf 'NAME=%s\nTITLE=%s\nPORT=%s\nDOMAIN=%s\nTOKEN=%s\n' "$name" "$(printf '%s' "${title:-$name}" | tr -d '\n\r')" "$LINK_PORT" "$domain" "$LINK_TOKEN" > "$dir/$name.env.tmp" )
  chown 1000:1000 "$dir/$name.env.tmp"; mv -f "$dir/$name.env.tmp" "$dir/$name.env"
  unset LINK_TOKEN
  ok "$name: handed to the owner console"
}

# Every institute on this server, for the console's "Add from this server" (no secrets): name, title, domain, port,
# switched on, demo. Written by the every-minute job.
portals_list() {
  local dir="${LMS_ROLLOUT_DIR:-/opt/lms-rollout}" name f
  [ -d "$dir" ] || return 0
  { printf 'vertex\t%s\t%s\t8000\t1\t0\n' "$(envget INSTITUTE_NAME "$CODE_DIR/.env" | tr -d '\t')" "$(envget DOMAIN "$CODE_DIR/site.env" 2>/dev/null)"
    for f in "$SITES_DIR"/*/site.env; do
      [ -f "$f" ] || continue; name="$(basename "$(dirname "$f")")"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$(envget TITLE "$f" | tr -d '\t')" "$(envget DOMAIN "$f")" \
        "$(envget LMS_PORT "$SITES_DIR/$name/compose.env")" "$( [ "$(envget ENABLED "$f")" = 0 ] && echo 0 || echo 1)" "$( [ "$(envget DEMO "$f")" = 1 ] && echo 1 || echo 0)"
    done; } > "$dir/portals.txt.tmp" 2>/dev/null && mv -f "$dir/portals.txt.tmp" "$dir/portals.txt" && chmod 644 "$dir/portals.txt"
}

console_owner() {     # asks for the owner's username and password; sets OWNER, HASH_B64
  local p1 p2
  printf 'Owner username [owner]: '; read -r OWNER; OWNER="${OWNER:-owner}"
  printf '%s' "$OWNER" | grep -Eq '^[A-Za-z0-9._-]{3,40}$' || die "Use 3-40 letters, digits, . _ or -."
  while :; do
    printf 'Owner password (12+ characters, not shown): '; read -rs p1; echo
    printf 'Again: '; read -rs p2; echo
    [ "$p1" = "$p2" ] || { warn "they differ"; continue; }
    [ "${#p1}" -ge 12 ] || { warn "at least 12 characters"; continue; }
    break
  done
  HASH_B64="$(printf '%s' "$p1" | in_image python -c 'import base64, sys; from argon2 import PasswordHasher; print(base64.b64encode(PasswordHasher().hash(sys.stdin.read()).encode()).decode())')"
  [ -n "$HASH_B64" ] || die "Could not make the password hash (is the vist-lms image here? deploy once first)."
}
console_code_app() {   # a new secret for the authenticator app; sets TOTP and shows the QR code once
  TOTP="$(in_image python -c 'import base64, secrets; print(base64.b32encode(secrets.token_bytes(20)).decode().rstrip("="))')"
  say "Add the console to your authenticator app (Google Authenticator, Microsoft Authenticator, 2FAS ...)"
  printf 'Scan this QR code, or type this key by hand: %s\n\n' "$TOTP"
  printf 'otpauth://totp/Owner%%20console:%s?secret=%s&issuer=Owner%%20console&digits=6&period=30' "$OWNER" "$TOTP" \
    | in_image python -c 'import sys, segno; segno.make(sys.stdin.read(), error="m").terminal(compact=True)' 2>/dev/null || true
  local w=""; while [ "$w" != "ADDED" ]; do printf '\nType ADDED when the app shows a 6-digit code for "Owner console": '; read -r w; done
  clear 2>/dev/null || true
}

console_setup() {
  need_root
  local domain="${1:-}"
  [ -n "$domain" ] || die "Use: sites.sh console-setup <domain>   e.g. sites.sh console-setup console.yourcompany.pk (point it to this server first)"
  printf '%s' "$domain" | grep -Eq '^([a-z0-9-]+\.)+[a-z]{2,}$' || die "That domain does not look right (lower-case, no https://)."
  [ -f "$CONSOLE_DIR/console.env" ] && die "The console is already set up in $CONSOLE_DIR. (console-password changes the owner's password.)"
  docker image inspect vist-lms:latest >/dev/null 2>&1 || die "The vist-lms image is missing: deploy once first."
  command -v nginx >/dev/null || die "nginx is needed."
  ss -ltn 2>/dev/null | grep -q ":$CONSOLE_PORT " && die "Port $CONSOLE_PORT is in use on this server."
  say "The owner (only you)"
  console_owner
  console_code_app
  mkdir -p "$CONSOLE_DIR/data" "$CONSOLE_DIR/backups"; chmod 700 "$CONSOLE_DIR"; chown 1000:1000 "$CONSOLE_DIR/data"; chmod 700 "$CONSOLE_DIR/data"
  bash "$CODE_DIR/scripts/server/rollout.sh" prepare            # the Updates page reads it; requests/ is the console's to write
  local SESSION; SESSION="$(rnd 48)"
  umask 077
  cat > "$CONSOLE_DIR/console.env" <<ENV
# The owner console (docs/owner-console.md). Secrets: never paste this file anywhere.
CONSOLE_OWNER_USERNAME=$OWNER
CONSOLE_OWNER_PASSWORD_HASH_B64=$HASH_B64
CONSOLE_TOTP_SECRET=$TOTP
CONSOLE_SESSION_SECRET=$SESSION
CONSOLE_PUBLIC_URL=https://$domain
CONSOLE_POLL_SECONDS=300
ENV
  printf 'CONSOLE_DIR=%s\nCONSOLE_PORT=%s\n' "$CONSOLE_DIR" "$CONSOLE_PORT" > "$CONSOLE_DIR/compose.env"
  printf 'DOMAIN=%s\n' "$domain" > "$CONSOLE_DIR/site.env"
  chmod 600 "$CONSOLE_DIR/console.env" "$CONSOLE_DIR/compose.env" "$CONSOLE_DIR/site.env"
  say "Starting the console"
  $(console_compose) up -d >/dev/null 2>&1 || die "The console did not start: $(console_compose) logs"
  local i; for i in $(seq 1 30); do curl -fsS "http://127.0.0.1:$CONSOLE_PORT/health" >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS "http://127.0.0.1:$CONSOLE_PORT/health" >/dev/null 2>&1 || die "The console is not answering. See: $(console_compose) logs"
  ok "console running on this server (port $CONSOLE_PORT)"
  say "Web address (nginx + HTTPS)"
  local avail="/etc/nginx/conf.d" conf; [ -d /etc/nginx/sites-available ] && avail="/etc/nginx/sites-available"
  conf="$avail/lms-console.conf"
  nginx_proxy_conf "$domain" "$CONSOLE_PORT" | grep -v 'location \^~ /internal/' > "$conf"
  [ -d /etc/nginx/sites-enabled ] && ln -sf "$conf" /etc/nginx/sites-enabled/lms-console.conf
  nginx -t >/dev/null 2>&1 && systemctl reload nginx || { rm -f "$conf" /etc/nginx/sites-enabled/lms-console.conf; die "nginx did not accept the console's site."; }
  local email; email="$(envget VAPID_SUBJECT "$CODE_DIR/.env" | sed 's/^mailto://')"
  [ -n "$email" ] || { printf 'E-mail for certificate expiry notices: '; read -r email; }
  if certbot --nginx -d "$domain" --non-interactive --agree-tos -m "$email" --redirect >/dev/null 2>&1; then ok "https://$domain"
  else warn "No HTTPS yet (does $domain point to this server?). Run later: certbot --nginx -d $domain --redirect. Without HTTPS the console cannot keep you signed in."; fi
  schedule
  printf '\nNext: on this server run  sites.sh console-link vertex  (and each institute), then open https://%s and add them.\n' "$domain"
}

console_password() {
  need_root
  [ -f "$CONSOLE_DIR/console.env" ] || die "The console is not set up (console-setup)."
  console_owner
  setkey "$CONSOLE_DIR/console.env" CONSOLE_OWNER_USERNAME OWNER
  setkey "$CONSOLE_DIR/console.env" CONSOLE_OWNER_PASSWORD_HASH_B64 HASH_B64
  printf 'Also move the sign-in code to a new phone / authenticator app? [y/N] '; local a; read -r a
  if [ "$a" = y ] || [ "$a" = Y ]; then console_code_app; setkey "$CONSOLE_DIR/console.env" CONSOLE_TOTP_SECRET TOTP; fi
  local SESSION; SESSION="$(rnd 48)"; setkey "$CONSOLE_DIR/console.env" CONSOLE_SESSION_SECRET SESSION     # signs everyone out
  chmod 600 "$CONSOLE_DIR/console.env"
  $(console_compose) up -d --force-recreate >/dev/null 2>&1 && ok "changed; signed out everywhere"
}

console_restart() {
  [ -f "$CONSOLE_DIR/console.env" ] || return 0
  bash "$CODE_DIR/scripts/server/rollout.sh" prepare >/dev/null 2>&1 || true
  $(console_compose) up -d --force-recreate >/dev/null 2>&1 || return 1
  local i; for i in $(seq 1 20); do curl -fsS "http://127.0.0.1:$CONSOLE_PORT/health" >/dev/null 2>&1 && return 0; sleep 2; done
  return 1
}

console_backup() {     # nightly: a consistent copy of the console's file, 30 kept (each institute also keeps its own licence)
  [ -f "$CONSOLE_DIR/data/console.db" ] || return 0
  local out; out="console-$(date +%Y%m%d-%H%M).db"
  docker run --rm -v "$CONSOLE_DIR/data:/data:ro" -v "$CONSOLE_DIR/backups:/out" vist-lms:latest \
    python -c "import sqlite3; s = sqlite3.connect('/data/console.db'); d = sqlite3.connect('/out/$out'); s.backup(d); d.close()" >/dev/null 2>&1 || return 1
  chmod 600 "$CONSOLE_DIR/backups/$out"
  ls -1t "$CONSOLE_DIR"/backups/console-*.db 2>/dev/null | tail -n +31 | xargs -r rm -f
}

# Sample fees, finance, payroll and store data on top of a demo's own students and staff (scripts/seed_demo_finance.py).
demo_finance() {
  local name="${1:-}"
  [ -n "$name" ] || die "Use: sites.sh demo-finance <name>   (the name 'sites.sh list' shows)"
  [ "$name" != vertex ] && [ -d "$SITES_DIR/$name" ] || die "No demo site called '$name'."
  grep -q '^DEMO_SITE=true' "$SITES_DIR/$name/.env" 2>/dev/null || die "'$name' is not a demo site: sample data is only ever added to demos."
  local C; C="$(site_compose "$name")"
  say "Adding sample fees, finance, payroll and store data to $name"
  local log="$SITES_DIR/$name/backups/demo-finance.log"
  mkdir -p "$SITES_DIR/$name/backups"
  if $C exec -T app python scripts/seed_demo_finance.py > "$log" 2>&1; then
    grep -vE '^(INFO|\S*\[2m)' "$log" | tail -n 25; ok "done"
  else
    tail -n 25 "$log"; die "It did not finish (log above; full log in $log)."
  fi
}

case "${1:-}" in
  list) list ;;
  add) shift; add "$@" ;;
  add-demo) shift; add_demo "$@" ;;
  demo-finance) demo_finance "${2:-}" ;;
  https) need_root; https "${2:-}" || exit 1 ;;
  domain) domain "${2:-}" "${3:-}" ;;
  disable) disable "${2:-}" ;;
  enable) enable "${2:-}" ;;
  backups-setup) backups_setup ;;
  backups-switch) backups_switch ;;
  backup) need_root; [ -n "${2:-}" ] || die "Use: sites.sh backup <name|vertex>"; [ -f "$STORE_CONF" ] || [ "${2:-}" = vertex ] || die "Run sites.sh backups-setup first."; backup_one "$2" ;;
  verify) need_root; verify_one "${2:-vertex}" ;;
  backup-all) need_root; backup_all ;;
  verify-all) need_root; verify_all ;;
  jobs) need_root; jobs_all ;;
  schedule) need_root; schedule && ok "scheduled jobs are up to date (crontab -l)" ;;
  console-setup) console_setup "${2:-}" ;;
  console-link) console_link "${2:-}" ;;
  console-link-auto) console_link_auto "${2:-}" ;;
  console-password) console_password ;;
  console-restart) need_root; console_restart && ok "console restarted" || die "the console did not come back: $(console_compose) logs" ;;
  console-backup) need_root; console_backup ;;
  rollout) need_root; shift; bash "$CODE_DIR/scripts/server/rollout.sh" "$@" ;;
  early) need_root; early "${2:-}" "${3:-}" ;;
  *) sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
