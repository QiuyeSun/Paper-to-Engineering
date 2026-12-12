#!/usr/bin/env bash
# Push a new read-only snapshot of Paper-to-Engineering to the ModelScope Studio space IES134/IES134.
#
#   deploy/modelscope_studio/redeploy.sh [--no-export] [--no-ies134-data] [-m "commit message"]
#
# Download packages that carry the IES134 data are exported by default (redistribution approved 2026-11-27, with the
# IES134 credit in each NOTICE); --no-ies134-data leaves them out of the snapshot.
#
# Steps: export the running site (http://127.0.0.1:8780) -> copy upload_gradio/ into the local clone of the
# space -> verify every file hash and smoke-test the server on a free local port -> commit -> push (git-lfs).
# The push uses the access token saved in the macOS keychain (git user name "oauth2"); nothing secret is read here.
# After the push, the space must still be redeployed on the web page (空间管理 -> 重新部署 -> 确认部署).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"                               # ai4r-ies134-batch
DIST="$(cd "$REPO/.." && pwd)/dist"
OUT="$DIST/modelscope_studio_snapshot"
SPACE="${MS_SPACE_DIR:-$DIST/ms_space_IES134}"
REMOTE="https://www.modelscope.cn/studios/IES134/IES134.git"
EXPORT=1
MSG=""
EXPORT_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-export) EXPORT=0 ;;
    --no-ies134-data) EXPORT_ARGS+=(--no-ies134-data) ;;
    -m) shift; MSG="${1:?-m needs a message}" ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "$EXPORT" = 1 ]; then
  curl -sf -o /dev/null http://127.0.0.1:8780/v2/ || { echo "site not running on 127.0.0.1:8780" >&2; exit 1; }
  python3 "$REPO/studio/web/tools/export_snapshot.py" --static-site ${EXPORT_ARGS[@]+"${EXPORT_ARGS[@]}"}
fi
UP="$OUT/upload_gradio"
# always ship the current deploy files, even with --no-export (the snapshot itself comes from the last export)
mkdir -p "$UP"
for f in app.py notice.html requirements.txt ms_deploy.json; do cp "$HERE/$f" "$UP/$f"; done
cp "$HERE/SPACE_README.md" "$UP/README.md"
for f in app.py notice.html requirements.txt ms_deploy.json README.md snapshot.zip; do
  [ -f "$UP/$f" ] || { echo "missing $UP/$f (run without --no-export)" >&2; exit 1; }
done
python3 - "$OUT/export_report.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
if r.get("privacy_problems") or r.get("missing"):
    sys.exit(f"export report not clean: privacy={len(r.get('privacy_problems') or [])} missing={len(r.get('missing') or [])}")
print(f"[redeploy] export {r['exported_at']}: {r['routes']} routes, {r['papers']} papers, {r['mb']} MB raw")
EOF

if [ ! -d "$SPACE/.git" ]; then
  git clone "$REMOTE" "$SPACE"          # prompts once for user name oauth2 + access token if the keychain has none
fi
cd "$SPACE"
git lfs install --local >/dev/null
git pull -q --ff-only origin master
for f in app.py notice.html requirements.txt ms_deploy.json README.md; do
  cp "$UP/$f" "$SPACE/$f"
done
# the snapshot goes up in 64 MB parts: the platform's build clones them in parallel
rm -f "${SPACE:?}/snapshot.zip" "${SPACE:?}"/snapshot.part[0-9][0-9].zip
python3 - "$UP/snapshot.zip" "$SPACE" <<'EOF'
import pathlib, sys
src, out, n = open(sys.argv[1], "rb"), pathlib.Path(sys.argv[2]), 0
while b := src.read(64 << 20):
    (out / f"snapshot.part{n:02d}.zip").write_bytes(b)
    n += 1
print(f"[redeploy] snapshot in {n} parts")
EOF
grep -q '^\*\.zip filter=lfs' .gitattributes || { echo "*.zip is not tracked by LFS in $SPACE/.gitattributes" >&2; exit 1; }

PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
LOG="$(mktemp -t ai4r_ms_smoke)"
python3 app.py --host 127.0.0.1 --port "$PORT" --verify --quiet --front plain >"$LOG" 2>&1 &
PID=$!
trap 'kill "$PID" 2>/dev/null || true' EXIT
for _ in $(seq 1 60); do curl -sf -o /dev/null "http://127.0.0.1:$PORT/v2/" && break; sleep 1; done
fail=0
for p in / /v2/ /v2/app.js /api/overview /api/compare; do
  c=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT$p"); [ "$c" = 200 ] || { echo "[smoke] $p -> $c" >&2; fail=1; }
done
c=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$PORT/api/solve"); [ "$c" = 403 ] || { echo "[smoke] POST -> $c (want 403)" >&2; fail=1; }
PYTHONDONTWRITEBYTECODE=1 python3 -c "import app,sys; s=app.Snapshot(app.find_snapshot(None)); sys.exit(0 if b'cleanHash' in s.read('v2/app.js') else 1)" \
  || { echo "[smoke] app.js in snapshot lacks the deep-link fix (cleanHash)" >&2; fail=1; }
kill -0 "$PID" 2>/dev/null || { echo "[smoke] server exited (hash check failed?):" >&2; cat "$LOG" >&2; fail=1; }
kill "$PID" 2>/dev/null || true; trap - EXIT
# Gradio front (what the platform runs): needs a Python with gradio, e.g. AI4R_GRADIO_PY=/path/to/venv/bin/python
if [ -n "${AI4R_GRADIO_PY:-}" ]; then
  GP=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
  "$AI4R_GRADIO_PY" app.py --host 127.0.0.1 --port "$GP" --quiet --front gradio >"$LOG.front" 2>&1 &
  GPID=$!
  for _ in $(seq 1 60); do curl -sf -o /dev/null "http://127.0.0.1:$GP/config" && break; sleep 1; done
  for p in /config /v2/ /api/overview /assets/logo.svg; do
    c=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GP$p"); [ "$c" = 200 ] || { echo "[smoke:gradio] $p -> $c" >&2; fail=1; }
  done
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$GP/api/solve"); [ "$c" = 403 ] || { echo "[smoke:gradio] POST -> $c" >&2; fail=1; }
  curl -s "http://127.0.0.1:$GP/" | grep -q "gradio" || { echo "[smoke:gradio] / is not the Gradio page" >&2; fail=1; }
  kill "$GPID" 2>/dev/null || true
  [ "$fail" = 0 ] && echo "[redeploy] Gradio front smoke test passed"
else
  echo "[redeploy] AI4R_GRADIO_PY not set: Gradio front not tested locally"
fi
[ "$fail" = 0 ] || { echo "[redeploy] smoke test failed; nothing committed" >&2; exit 1; }
echo "[redeploy] local smoke test passed on port $PORT"

git add -A
if git diff --cached --quiet; then
  echo "[redeploy] space already has this snapshot; nothing to push"
else
  git -c user.name=IES134 commit -q -m "${MSG:-Paper-to-Engineering read-only snapshot $(python3 -c "import json;print(json.load(open('$OUT/export_report.json'))['exported_at'][:16])")}"
  # the server prints long "remote: event=…" hook diagnostics; keep only real messages
  GIT_TERMINAL_PROMPT=0 git push -q origin master 2>&1 | grep -v "^remote: event=" || true
  [ "$(git rev-parse HEAD)" = "$(GIT_TERMINAL_PROMPT=0 git ls-remote origin refs/heads/master | cut -f1)" ] || { echo "[redeploy] push did not land" >&2; exit 1; }
  echo "[redeploy] pushed $(git rev-parse --short HEAD)"
fi
echo "[redeploy] next: https://www.modelscope.cn/studios/IES134/IES134/settings -> 重新部署 -> 确认部署 (build ~10 min)"
