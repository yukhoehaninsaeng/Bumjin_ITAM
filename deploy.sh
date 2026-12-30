#!/usr/bin/env bash
# One-click build, migrate, legacy import (optional), and start for Linux / Synology NAS Docker.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ENV_FILE:-$ROOT_DIR/.platform.env}"
COMPOSE_FILE="$ROOT_DIR/compose.platform.yml"
export DOCKER_BUILDKIT="${DOCKER_BUILDKIT:-1}"

if [ ! -f "$ENV_FILE" ]; then
  echo "[1/5] Generating $ENV_FILE (first run)..."
  python3 - <<'PY' > "$ENV_FILE"
import base64, os, secrets
db_pw = secrets.token_urlsafe(24)
dj_key = secrets.token_urlsafe(48)
fernet_key = base64.urlsafe_b64encode(os.urandom(32)).decode()
print(f"PLATFORM_DB_PASSWORD={db_pw}")
print(f"DJANGO_SECRET_KEY={dj_key}")
print(f"ITAM_SETTINGS_KEY={fernet_key}")
print("ITAM_ALLOWED_HOSTS=localhost,127.0.0.1")
print("ITAM_CSRF_ORIGINS=")
print("ITAM_TRUST_HTTPS_PROXY=0")
print("ITAM_BIND_HOST=127.0.0.1")
PY
  chmod 600 "$ENV_FILE"
  echo "  -> Created $ENV_FILE. Update ITAM_ALLOWED_HOSTS / ITAM_CSRF_ORIGINS for your domain."
fi

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

BIND_HOST="${ITAM_BIND_HOST:-127.0.0.1}"
LEGACY_DIR="$ROOT_DIR/platform/data/ldap-legacy"

if docker compose version >/dev/null 2>&1; then
  echo "[2/5] Building platform image (docker compose)..."
  docker compose -f "$COMPOSE_FILE" build

  echo "[3/5] Starting database and applying migrations..."
  docker compose -f "$COMPOSE_FILE" up -d db
  docker compose -f "$COMPOSE_FILE" run --rm web python manage.py migrate --noinput
  docker compose -f "$COMPOSE_FILE" run --rm web python manage.py collectstatic --noinput

  if [ -f "$LEGACY_DIR/ldap_expiry.csv" ]; then
    echo "[4/5] Importing legacy VPN CSV/JSON from platform/data/ldap-legacy..."
    EXTRA_ARGS=""
    [ -f "$LEGACY_DIR/ldap_history.csv" ] && EXTRA_ARGS="$EXTRA_ARGS --history /legacy/ldap_history.csv"
    [ -f "$LEGACY_DIR/gw_processed.json" ] && EXTRA_ARGS="$EXTRA_ARGS --processed /legacy/gw_processed.json"
    [ -f "$LEGACY_DIR/gw_excluded.json" ] && EXTRA_ARGS="$EXTRA_ARGS --excluded /legacy/gw_excluded.json"
    docker compose -f "$COMPOSE_FILE" run --rm -v "$LEGACY_DIR:/legacy:ro" web \
      python manage.py import_directory_legacy --leases /legacy/ldap_expiry.csv $EXTRA_ARGS --apply || true
  else
    echo "[4/5] Skipping legacy CSV import (no platform/data/ldap-legacy/ldap_expiry.csv)."
  fi

  echo "[5/5] Starting web, VPN/LDAP worker, and ticket mail worker..."
  docker compose -f "$COMPOSE_FILE" up -d web worker mail_worker
  ADMIN_HINT_CMD="docker compose -f $COMPOSE_FILE exec web"
else
  echo "[2/5] Building platform image (docker CLI mode)..."
  NET_NAME="bumjin_platform_net"
  DB_CONT="bumjin-platform-db"
  WEB_CONT="bumjin-platform-web"
  WORKER_CONT="bumjin-platform-worker"
  MAIL_CONT="bumjin-platform-mail-worker"
  IMAGE_TAG="bumjin-itam-platform:latest"
  DB_URL="postgresql://itam:${PLATFORM_DB_PASSWORD}@${DB_CONT}:5432/itam"

  docker network inspect "$NET_NAME" >/dev/null 2>&1 || docker network create "$NET_NAME"
  docker volume inspect platform_db >/dev/null 2>&1 || docker volume create platform_db >/dev/null
  docker volume inspect platform_files >/dev/null 2>&1 || docker volume create platform_files >/dev/null

  docker build -t "$IMAGE_TAG" "$ROOT_DIR/platform"

  echo "[3/5] Starting database and applying migrations..."
  if ! docker ps -a --format '{{.Names}}' | grep -qx "$DB_CONT"; then
    docker run -d --name "$DB_CONT" --restart unless-stopped \
      --network "$NET_NAME" \
      -e POSTGRES_USER=itam \
      -e POSTGRES_DB=itam \
      -e "POSTGRES_PASSWORD=$PLATFORM_DB_PASSWORD" \
      -v platform_db:/var/lib/postgresql/data \
      postgres:16
  else
    docker start "$DB_CONT" >/dev/null
  fi

  echo "  -> Waiting for PostgreSQL..."
  for _ in $(seq 1 30); do
    if docker exec "$DB_CONT" pg_isready -U itam -d itam >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done

  docker run --rm --network "$NET_NAME" \
    -e "DATABASE_URL=$DB_URL" \
    -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
    -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
    -v platform_files:/data \
    "$IMAGE_TAG" python manage.py migrate --noinput

  docker run --rm --network "$NET_NAME" \
    -e "DATABASE_URL=$DB_URL" \
    -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
    -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
    -v platform_files:/data \
    "$IMAGE_TAG" python manage.py collectstatic --noinput

  if [ -f "$LEGACY_DIR/ldap_expiry.csv" ]; then
    echo "[4/5] Importing legacy VPN CSV/JSON from platform/data/ldap-legacy..."
    EXTRA_ARGS=""
    [ -f "$LEGACY_DIR/ldap_history.csv" ] && EXTRA_ARGS="$EXTRA_ARGS --history /legacy/ldap_history.csv"
    [ -f "$LEGACY_DIR/gw_processed.json" ] && EXTRA_ARGS="$EXTRA_ARGS --processed /legacy/gw_processed.json"
    [ -f "$LEGACY_DIR/gw_excluded.json" ] && EXTRA_ARGS="$EXTRA_ARGS --excluded /legacy/gw_excluded.json"
    docker run --rm --network "$NET_NAME" \
      -e "DATABASE_URL=$DB_URL" \
      -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
      -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
      -v "$LEGACY_DIR:/legacy:ro" \
      "$IMAGE_TAG" python manage.py import_directory_legacy --leases /legacy/ldap_expiry.csv $EXTRA_ARGS --apply || true
  else
    echo "[4/5] Skipping legacy CSV import (no platform/data/ldap-legacy/ldap_expiry.csv)."
  fi

  echo "[5/5] Starting web, VPN/LDAP worker, and ticket mail worker..."
  for c in "$WEB_CONT" "$WORKER_CONT" "$MAIL_CONT"; do
    docker rm -f "$c" >/dev/null 2>&1 || true
  done

  docker run -d --name "$WEB_CONT" --restart unless-stopped \
    --network "$NET_NAME" \
    -p "${BIND_HOST}:1881:8000" \
    -e "DATABASE_URL=$DB_URL" \
    -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
    -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
    -e "ITAM_ALLOWED_HOSTS=${ITAM_ALLOWED_HOSTS:-localhost,127.0.0.1}" \
    -e "ITAM_CSRF_ORIGINS=${ITAM_CSRF_ORIGINS:-}" \
    -e "ITAM_TRUST_HTTPS_PROXY=${ITAM_TRUST_HTTPS_PROXY:-0}" \
    -e "ITAM_DEBUG=${ITAM_DEBUG:-0}" \
    -v platform_files:/data \
    --read-only --tmpfs /tmp:rw,noexec,nosuid,size=256m \
    --cap-drop ALL --security-opt no-new-privileges:true \
    "$IMAGE_TAG"

  docker run -d --name "$WORKER_CONT" --restart unless-stopped \
    --network "$NET_NAME" \
    -e "DATABASE_URL=$DB_URL" \
    -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
    -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
    -v platform_files:/data \
    --read-only --tmpfs /tmp:rw,noexec,nosuid,size=128m \
    --cap-drop ALL --security-opt no-new-privileges:true \
    "$IMAGE_TAG" python manage.py process_directory_access --apply --watch --interval 300

  docker run -d --name "$MAIL_CONT" --restart unless-stopped \
    --network "$NET_NAME" \
    -e "DATABASE_URL=$DB_URL" \
    -e "DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY" \
    -e "ITAM_SETTINGS_KEY=${ITAM_SETTINGS_KEY:-}" \
    -v platform_files:/data \
    --read-only --tmpfs /tmp:rw,noexec,nosuid,size=128m \
    --cap-drop ALL --security-opt no-new-privileges:true \
    "$IMAGE_TAG" python manage.py process_ticket_mail --watch --interval 60

  ADMIN_HINT_CMD="docker exec -it $WEB_CONT"
fi

echo ""
echo "Done! Service is running on http://${BIND_HOST}:1881"
echo "If no system_admin exists yet, run:"
echo "  ${ADMIN_HINT_CMD} python manage.py createsuperuser"
echo "  ${ADMIN_HINT_CMD} python manage.py bootstrap_system_admin <username>"
