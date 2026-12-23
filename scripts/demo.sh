#!/usr/bin/env bash
# One-command demo: start the engine, wait for health, POST a bundled payload,
# print where the rendered video landed.
#
#   ./scripts/demo.sh            # pull prebuilt image (fast) + start + render
#   BUILD=1 ./scripts/demo.sh    # build the image from source instead of pulling
#   PAYLOAD=sample_assets/demo_payload_clips.json ./scripts/demo.sh   # clips payload
#   KEEP=1 ./scripts/demo.sh     # leave the container running afterwards
set -euo pipefail
cd "$(dirname "$0")/.."

PAYLOAD="${PAYLOAD:-sample_assets/demo_payload.json}"
PORT="${PORT:-5000}"
BASE="http://127.0.0.1:${PORT}"

cleanup() {
  if [ "${KEEP:-0}" != "1" ]; then
    echo "==> stopping container (KEEP=1 to keep it running)"
    docker compose down >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

if [ "${BUILD:-0}" = "1" ]; then
  echo "==> building image from source (docker compose up -d --build)"
  docker compose up -d --build
else
  echo "==> pulling prebuilt image (docker compose pull)"
  docker compose pull --quiet engine || docker compose pull engine
  echo "==> starting engine (docker compose up -d)"
  docker compose up -d
fi

echo "==> waiting for ${BASE}/health"
for i in $(seq 1 60); do
  if curl -fsS "${BASE}/health" >/dev/null 2>&1; then break; fi
  if [ "$i" -eq 60 ]; then
    echo "engine did not become healthy in time; see: docker compose logs" >&2
    exit 1
  fi
  sleep 2
done
curl -fsS "${BASE}/health" | head -c 300; echo

echo "==> POST /create_video_shorts (${PAYLOAD})"
RESP=$(curl -sS --max-time 1800 -X POST "${BASE}/create_video_shorts" \
  -H 'Content-Type: application/json' \
  --data-binary @"${PAYLOAD}")
echo "$RESP"

if echo "$RESP" | grep -q '"success": *true'; then
  echo
  echo "==> done. Video is on the host at:"
  echo "    sample_assets/final/$(basename "$(echo "$RESP" | sed -E 's/.*"video_path": *"([^"]+)".*/\1/')")"
  echo "    (served at ${BASE}/serve_video/<filename>)"
else
  echo "render failed — see: docker compose logs -f engine" >&2
  exit 1
fi
