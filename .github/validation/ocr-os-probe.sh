#!/usr/bin/env bash
# Validation-only harness. Runs only in an explicitly created private namespace.
set -euo pipefail
umask 077
repo=$1
work=$2
cd "$repo"
py="$repo/.venv/bin/python"
mount --make-rprivate /
ip link set lo up
mkdir "$work"/{detector,recognizer,state,home}
printf 'synthetic detection mount fixture\n' > "$work/detector/fixture.txt"
printf 'synthetic recognition mount fixture\n' > "$work/recognizer/fixture.txt"
for model in "$work/detector" "$work/recognizer"; do
  mount --bind "$model" "$model"
  mount -o remount,bind,ro "$model"
done
export HOME="$work/home" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export POSTER_DATA_DIR="$work/state/posters" POSTER_EXECUTION_DB="$work/state/executions.sqlite3"
export POSTER_CHECKPOINT_DB="$work/state/checkpoints.sqlite3" POSTER_DESIGN_DB="$work/state/designs.sqlite3"
export POSTER_DESIGN_ASSET_DIR="$work/state/assets" POSTER_IMAGE_PROVIDER=dashscope
export POSTER_DESIGN_OCR_RUNS_ENABLED=0
export POSTER_DESIGN_OCR_MODEL_CONFIG_JSON
POSTER_DESIGN_OCR_MODEL_CONFIG_JSON=$("$py" - "$work" <<'PY'
import json
import sys
from pathlib import Path
from app.designs.ocr_model_policy import model_directory_sha256
root = Path(sys.argv[1])
det, rec = root / "detector", root / "recognizer"
print(json.dumps({
    "schema_version": 1,
    "text_detection_model_dir": str(det),
    "text_recognition_model_dir": str(rec),
    "text_detection_sha256": model_directory_sha256(det),
    "text_recognition_sha256": model_directory_sha256(rec),
}))
PY
)
"$py" -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1 >"$work/server.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true' EXIT
ready=0
for _ in $(seq 1 45); do
  if curl -fsS --noproxy '*' http://127.0.0.1:8765/health >"$work/health.json" 2>/dev/null; then
    ready=1
    break
  fi
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then echo "Real Uvicorn health did not become ready"; exit 1; fi
test -r "/proc/$pid/task/$pid/children"
echo "Real Uvicorn HTTP health: PASS; actual procfs children available"
"$py" - <<'PY'
import errno
import socket
for family, dest in ((socket.AF_INET, ("192.0.2.1", 9)), (socket.AF_INET6, ("2001:db8::1", 9, 0, 0))):
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        assert sock.connect_ex(dest) == errno.ENETUNREACH
print("Actual TEST-NET IPv4 / IPv6 connect: ENETUNREACH")
PY
observe() {
  "$py" -m scripts.verify_ocr_os_isolation --repo "$repo" --server-pid "$pid" \
    --detection-model-dir "$work/detector" --recognition-model-dir "$work/recognizer" \
    --output "$work/$1.json"
}
verify_positive() {
  observe "$1" || {
    # Emit only the observer's fixed reason for this disposable synthetic environment.
    "$py" - "$pid" "$work" <<'PY'
import sys
from pathlib import Path
from scripts.verify_ocr_os_isolation import IsolationError, inspect_isolation
try:
    inspect_isolation(Path("/proc"), int(sys.argv[1]), detection_model_dir=sys.argv[2]+"/detector",
                      recognition_model_dir=sys.argv[2]+"/recognizer")
except IsolationError as exc:
    print(f"Observer refusal category: {exc}")
    raise SystemExit(2) from None
PY
    return 1
  }
  "$py" - "$work/$1.json" <<'PY'
import json
import sys
from pathlib import Path
p = Path(sys.argv[1])
r = json.loads(p.read_text())
assert p.stat().st_mode & 0o777 == 0o600
assert r["status"] == "LOCAL_OS_ISOLATION_OBSERVED_UNATTESTED"
assert r["network_interfaces"] == ["lo"]
assert r["model_mounts_read_only_observed"] is True
assert all(r[k] is False for k in ("server_process_verified", "egress_denied_verified",
                                 "runtime_attested", "quality_verified", "release_ready"))
print(json.dumps({k: r[k] for k in (
    "status", "network_interfaces", "ipv4_route_interfaces", "ipv6_route_interfaces",
    "model_mounts_read_only_observed", "server_process_verified", "egress_denied_verified",
    "runtime_attested", "quality_verified", "release_ready")}, sort_keys=True))
PY
}
verify_refusal() {
  local rc=0
  observe "$1" || rc=$?
  test "$rc" = 2
  test ! -e "$work/$1.json"
  echo "$1: refused exit 2, no report"
}
verify_positive initial
mount -o remount,bind,rw "$work/detector"
verify_refusal writable-model
mount -o remount,bind,ro "$work/detector"
verify_positive mount-restored
ip route add default dev lo
verify_refusal default-ipv4-route
ip route del default dev lo
verify_positive route-restored
echo "PASS: real Linux positive/restored observation, writable mount and default route refusals. NO OCR / NO attestation."
