#!/usr/bin/env bash
set -euo pipefail

REPO_API_DIR="${REPO_API_DIR:-/home/fsirio/biometric-ai-platform/api}"
HOMELAB_DIR="${HOMELAB_DIR:-/home/fsirio/homelab/biometric-coach}"
IMAGE_NAME="biometric-api:local-ai-loop"
ROLLBACK_TAG="biometric-api:rollback-prev"
LOOP_TAG="${LOOP_TAG:-latest-loop}"
APP_UID="${APP_UID:-1001}"
APP_GID="${APP_GID:-1001}"
ATHLETE_CHECK_ID="${ATHLETE_CHECK_ID:-fsirio}"

rollback() {
  echo "[rollback] Deployment verification failed! Restoring ${ROLLBACK_TAG}..."
  if docker image inspect "${ROLLBACK_TAG}" >/dev/null 2>&1; then
    docker tag "${ROLLBACK_TAG}" "${IMAGE_NAME}"
    (cd "${HOMELAB_DIR}" && docker compose up -d --force-recreate)
    echo "[rollback] Restored previous container image."
  else
    echo "[rollback] WARNING: ${ROLLBACK_TAG} not found; manual rollback required."
  fi
  docker logs --tail 40 biometric-coach-api 2>&1 || true
  exit 1
}

if docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
  echo "[deploy] Snapshotting current ${IMAGE_NAME} -> ${ROLLBACK_TAG}"
  docker tag "${IMAGE_NAME}" "${ROLLBACK_TAG}"
fi

echo "[deploy] Building ${IMAGE_NAME} (tag: biometric-api:${LOOP_TAG}, uid=${APP_UID}, gid=${APP_GID})"
docker build \
  --build-arg "APP_UID=${APP_UID}" \
  --build-arg "APP_GID=${APP_GID}" \
  -t "${IMAGE_NAME}" \
  -t "biometric-api:${LOOP_TAG}" \
  "${REPO_API_DIR}"

echo "[deploy] Validating compose config and recreating biometric-coach-api"
(cd "${HOMELAB_DIR}" && docker compose config -q && docker compose up -d --force-recreate)

echo "[deploy] Running automated smoke checks..."
if ! docker exec biometric-coach-api python -c "
import time, urllib.request
for _ in range(20):
    try:
        if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200:
            break
    except Exception:
        time.sleep(1)
else:
    raise RuntimeError('/health did not become ready in time')

paths = [
    '/health',
    '/dashboard',
    '/manifest.webmanifest',
    '/sw.js',
    '/api/v1/athlete',
    '/api/v1/gamification/summary?user_id=${ATHLETE_CHECK_ID}',
    '/dashboard/data?user_id=${ATHLETE_CHECK_ID}',
]
for p in paths:
    status = urllib.request.urlopen('http://127.0.0.1:8000' + p, timeout=20).status
    print(f'  OK {p} -> {status}')
    if status != 200:
        raise RuntimeError(f'Smoke check failed for {p}: {status}')
"; then
  rollback
fi

echo "[deploy] SUCCESS: ${IMAGE_NAME} (${LOOP_TAG}) is live and healthy."
