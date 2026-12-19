#!/usr/bin/env bash
# Additional synthetic release cases only. The workflow runs the unchanged
# production native qualification first, under the same isolation and lock.
set -euo pipefail
if [[ ${1:-} != inside ]]; then
  root="${RUNNER_TEMP:?}/scan-resilience"
  mkdir -p "$root/home" "$root/tmp"
  outer="$(readlink /proc/self/ns/net)"
  sudo unshare --net --fork bash -c '
    set -euo pipefail
    ip link set lo up
    exec setpriv --reuid="$1" --regid="$2" --init-groups --no-new-privs \
      env -i PATH="$3" HOME="$4/home" TMPDIR="$4/tmp" LANG=C.UTF-8 TZ=UTC \
      PYTHONDONTWRITEBYTECODE=1 GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1 \
      R_LIBS_USER="$5" R_LIBS_SITE="$6" R_HOME="$7" LD_LIBRARY_PATH="$8" \
      R_ENVIRON_USER=/dev/null R_PROFILE_USER=/dev/null R_MAKEVARS_USER=/dev/null \
      python3 -B tests/soil_moisture/run_sms_hosted_qualification.py supervise \
        --output "$4/monitor" --seconds 480 -- \
        bash "$9" inside "${10}" "${11}" "${12}"
  ' namespace-setup "$(id -u)" "$(id -g)" "$PATH" "$root" \
    "${R_LIBS_USER:?}" "${R_LIBS_SITE:-}" "${R_HOME:-}" "${LD_LIBRARY_PATH:-}" \
    "$0" "$outer" "$RUNNER_TEMP/scan-control" "$GITHUB_SHA"
  exit
fi

# A network namespace alone does not remount sysfs. Query the child's
# namespace via procfs and the kernel interface list, as the unprivileged UID.
trap 'echo "SCAN qualification failed at driver line $LINENO" >&2' ERR
python3 -B - "$2" <<'PY'
import os, pathlib, socket, sys
assert os.geteuid() != 0, "privileged test process"
assert os.readlink("/proc/self/ns/net") != sys.argv[1], "shared network namespace"
assert [name for _, name in socket.if_nameindex()] == ["lo"], "unexpected network interface"
assert len(pathlib.Path("/proc/self/net/route").read_text().splitlines()) == 1, "unexpected route"
print("SCAN isolation verified, non-root, loopback only")
PY
export PYTHONPATH="$PWD/scripts:$PWD/tests:$PWD/tests/soil_moisture"
python3 -B - "$3" "$4" <<'PY'
import json, os, pathlib, sys
from scan_operational_guard import qualified_runtime
assert not any(any(word in k.upper() for word in ("TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")) for k in os.environ)
control = pathlib.Path(sys.argv[1])
proof = json.loads((control / "hosted-qualification.json").read_bytes())
lock = json.loads((control / "runtime-lock.json").read_bytes())
assert proof["source_sha"] == sys.argv[2] and proof["status"] == "PASS" and proof["platform"] == "linux"
print("SCAN Linux loopback only", proof["runtime"], qualified_runtime({"kind":"standing"}, lock, proof))
PY

# Only fixed test names and bounded synthetic counters leave the disposable runner.
export SCAN_R_RECEIPT_TEST_DIR="$TMPDIR/receipts"
suite=tests/soil_moisture
echo "SCAN receipt serialization"
Rscript --vanilla "$suite/test_scan_failure_recording.R" "$SCAN_R_RECEIPT_TEST_DIR" >"$TMPDIR/receipt.log" 2>&1
echo "SCAN one- and two-calendar-year recovery"
grid_status=0
Rscript --vanilla "$suite/test_scan_calendar_account.R" >"$TMPDIR/calendar.log" 2>&1 || grid_status=$?
grep -E '^PASS (post-grid|operating day)' "$TMPDIR/calendar.log" | cut -c1-120
test "$grid_status" = 0
grep -q '^PASS post-grid recover 2027-01-01 30 ' "$TMPDIR/calendar.log"
grep -q '^PASS post-grid recover 2027-01-02 58 ' "$TMPDIR/calendar.log"
python3 -B - <<'PY'
import io, unittest
suite = unittest.defaultTestLoader.loadTestsFromNames(
    ["test_scan_operational", "test_scan_failure_recording.FailureTests"])
result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
for test, _ in result.errors + result.failures + result.skipped:
    print("Incomplete", test.id()[:160])
print("SCAN tests", result.testsRun, "errors", len(result.errors), "failures", len(result.failures),
      "skipped", len(result.skipped))
if not result.testsRun or not result.wasSuccessful() or result.skipped:
    raise SystemExit(1)
PY
