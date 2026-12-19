# Rollback Strategy & Runbook

Every improvement loop on `feat/ai-improvement-loop` is built to be **safely reversible in under 30 seconds** at both Git and Docker runtime layers.

## 1. Git Rollback (Code & ADRs)

- Every loop is an isolated, verified Conventional Commit (`<type>(loop-NN): ...`) on `feat/ai-improvement-loop`.
- To undo a single regressive loop cleanly:
  ```bash
  git revert <commit-sha>
  git push origin feat/ai-improvement-loop
  ```
- To inspect the exact history of all loops:
  ```bash
  git log --oneline -n 15
  ```

## 2. Docker Image Rollback (Homelab Runtime)

Use `scripts/deploy_homelab_safe.sh` for every homelab deployment:

```bash
LOOP_TAG=loop-13 bash scripts/deploy_homelab_safe.sh
```

What the script guarantees:
1. Snapshots the currently deployed `biometric-api:local-ai-loop` as `biometric-api:rollback-prev`.
2. Builds the new image with host UID/GID (`APP_UID=1001`, `APP_GID=1001`) and tags it `biometric-api:${LOOP_TAG}`.
3. Validates `docker compose config -q` and recreates `biometric-coach-api`.
4. Executes automated HTTP 200 smoke checks inside the container:
   - `/health`
   - `/dashboard`
   - `/manifest.webmanifest`
   - `/sw.js`
   - `/api/v1/athlete`
   - `/api/v1/gamification/summary`
   - `/dashboard/data?user_id=fsirio`
5. **Auto-rollback:** If any check fails, it automatically restores `biometric-api:rollback-prev` → `biometric-api:local-ai-loop`, restarts the container, dumps logs, and exits non-zero.

## 3. Manual 1-Command Rollback

```bash
docker tag biometric-api:rollback-prev biometric-api:local-ai-loop \
  && cd ~/homelab/biometric-coach \
  && docker compose up -d --force-recreate
```

Compose backups are stored alongside `~/homelab/biometric-coach/docker-compose.yml` (e.g., `docker-compose.yml.bak-20261219`).
