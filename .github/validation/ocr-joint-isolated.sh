#!/usr/bin/env bash
set -euo pipefail
umask 077
repo=$1
harness=$2
work=$3
out="$work/out"
det="$work/models/detection"
rec="$work/models/recognition"
cd "$repo"
py="$repo/.venv/bin/python"
mount --make-rprivate /
ip link set lo up
mkdir "$work"/{state,home}
for m in "$det" "$rec"; do
    mount --bind "$m" "$m"
    mount -o remount,bind,ro "$m"
done
export HOME="$work/home" HF_HOME="$work/home/hf" HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True PADDLE_PDX_MODEL_SOURCE=huggingface
export CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=2 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$repo"
export POSTER_DATA_DIR="$work/state/posters" POSTER_EXECUTION_DB="$work/state/executions.sqlite3"
export POSTER_CHECKPOINT_DB="$work/state/checkpoints.sqlite3" POSTER_DESIGN_DB="$work/state/designs.sqlite3"
export POSTER_DESIGN_ASSET_DIR="$work/state/assets" POSTER_IMAGE_PROVIDER=dashscope POSTER_DESIGN_OCR_RUNS_ENABLED=1
export POSTER_DESIGN_OCR_MODEL_CONFIG_JSON
POSTER_DESIGN_OCR_MODEL_CONFIG_JSON=$("$py" - "$det" "$rec" <<'PY'
import json,sys
from pathlib import Path
from app.designs.ocr_model_policy import model_directory_sha256
a,b=map(Path,sys.argv[1:])
assert model_directory_sha256(a) == "f125b65fc1b6f791077068ab985ada236b40ead3971f650bd91bea815fc5f15f"
assert model_directory_sha256(b) == "3eab53eeb414bc46ff9627a94063226186fe220c1e86471ddb61b9ad029cf78b"
print(json.dumps({"schema_version":1,"text_detection_model_dir":str(a),"text_recognition_model_dir":str(b),"text_detection_sha256":model_directory_sha256(a),"text_recognition_sha256":model_directory_sha256(b)},separators=(",",":")))
PY
)
readarray -t secret < <("$py" - <<'PY'
import secrets,hashlib,json
a,b=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
print(a);print(b)
print(json.dumps({"local-qa-approver":{"token_sha256":hashlib.sha256(a.encode()).hexdigest(),"scopes":["approve"]},"local-qa-exporter":{"token_sha256":hashlib.sha256(b.encode()).hexdigest(),"scopes":["export"]}},separators=(",",":")))
PY
)
export POSTER_SMOKE_APPROVER_TOKEN="${secret[0]}" POSTER_SMOKE_EXPORTER_TOKEN="${secret[1]}" POSTER_DESIGN_REVIEWERS_JSON="${secret[2]}"
unset secret
font=$(fc-match -f '%{file}\n' 'Noto Sans CJK SC' | head -1)
test -f "$font"
git rev-parse HEAD > "$out/server-checkout.sha"
test "$(git rev-parse HEAD^{tree})" = 8d9983a00923746e37244d1c09ded862e07af007
test "$(git rev-parse HEAD)" = 11152d6515096d43c31916d9ee5ea952799e26af
"$py" -m scripts.collect_ocr_runtime_manifest --repo "$repo" --font "$font" --output "$out/runtime-manifest.json"
echo "Runtime manifest collected from clean exact joint tree"
"$py" -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1 > "$work/server.log" 2>&1 &
pid=$!
cleanup() {
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    grep 'HTTP/1.1' "$work/server.log" | sed -E 's/127\.0\.0\.1:[0-9]+/loopback-client/g' > "$out/http-statuses.txt" || true
}
trap cleanup EXIT
ready=0
for i in $(seq 1 60); do
    if curl -fsS --noproxy '*' http://127.0.0.1:8765/health > "$out/health.json" 2>/dev/null; then ready=1; break; fi
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep 1
done
test "$ready" = 1
test -r "/proc/$pid/task/$pid/children"
"$py" - <<'PY'
import errno,socket
for family,dest in ((socket.AF_INET,("192.0.2.1",9)),(socket.AF_INET6,("2001:db8::1",9,0,0))):
    with socket.socket(family,socket.SOCK_STREAM) as s:
        s.settimeout(1)
        assert s.connect_ex(dest)==errno.ENETUNREACH
print("Actual IPv4 and IPv6 TEST-NET unreachable")
PY
observe() {
  "$py" -m scripts.verify_ocr_os_isolation --repo "$repo" --server-pid "$pid" \
    --detection-model-dir "$det" --recognition-model-dir "$rec" --output "$out/$1.json"
  "$py" - "$out/$1.json" "$out/runtime-manifest.json" <<'PY'
import json,sys
r,m=map(lambda f:json.load(open(f)),sys.argv[1:])
assert r["status"] == "LOCAL_OS_ISOLATION_OBSERVED_UNATTESTED"
assert r["model_profile_sha256"]==m["model_profile_sha256"]
assert r["model_mounts_read_only_observed"] and r["network_interfaces"]==["lo"]
assert all(r[k] is False for k in ("server_process_verified","egress_denied_verified","runtime_attested","quality_verified","release_ready"))
print("Formal OS observer PASS and exact manifest profile binding; all authority flags false")
PY
}
observe os-isolation-before
# Exactly one new OCR operation. Smoke script itself performs documented exact-ID replay.
"$py" -m scripts.run_design_ocr_smoke --keep-approved --run-model --confirm-isolated-server \
  --origin http://127.0.0.1:8765 --timeout 300 --output-dir "$out/smoke" --digest-file "$out/bundle.sha256" \
  > "$out/smoke-summary.json"
"$py" -m scripts.verify_design_ocr_smoke_manifest --manifest "$out/runtime-manifest.json" \
  --bundle "$out/smoke/evidence.json" --expected-bundle-sha256 "$(cat "$out/bundle.sha256")" \
  --expected-git-commit "$(cat "$out/server-checkout.sha")" --output "$out/manifest-binding.json"
echo "Real OCR operation and manifest binding passed"
"$py" "$harness/ocr-joint-drift.py" "$out" "$work/state" "$det" "$rec"
observe os-isolation-after
# The saved log is plaintext only in the disposable private directory; never printed.
grep 'HTTP/1.1' "$work/server.log" | sed -E 's/127\.0\.0\.1:[0-9]+/loopback-client/g' > "$out/http-statuses.txt"
"$py" - "$out" <<'PY'
import json,sys
from pathlib import Path
p=Path(sys.argv[1]); s=json.loads((p/"smoke-summary.json").read_text()); j=json.loads((p/"smoke/journal.json").read_text()); d=json.loads((p/"drift-and-stale-summary.json").read_text())
logs=(p/"http-statuses.txt").read_text().splitlines()
posts=[l for l in logs if "POST " in l and "/ocr-runs HTTP/1.1" in l]
assert len(posts)==2 and "201 Created" in posts[0] and "200 OK" in posts[1]
assert s["execution_state"]=="EXECUTED" and d["sqlite_journal_rows"]==1 and d["journal_unchanged"]
print(json.dumps({"status":"JOINT_LOCAL_SMOKE_CONSISTENT_UNATTESTED","operation_id":j["operation_id"],"bundle_sha256":s["bundle_sha256"],"observations":len(j["observations"]),"inference_elapsed_ms":j["runtime"]["inference_elapsed_ms"],"model_drift_http":503,"asset_drift_http":409,"stale_revision_http":409,"journal_rows":1,"journal_unchanged":True,"new_ocr_posts":1,"same_id_replays":1,"formal_observer_before_after":"PASS","runtime_attested":False,"quality_verified":False,"release_ready":False},sort_keys=True))
PY
