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
        bash "$9" inside "${10}" "${11}" "${12}" "${13}" "${14}"
  ' namespace-setup "$(id -u)" "$(id -g)" "$PATH" "$root" \
    "${R_LIBS_USER:?}" "${R_LIBS_SITE:-}" "${R_HOME:-}" "${LD_LIBRARY_PATH:-}" \
    "$0" "$outer" "$RUNNER_TEMP/scan-control" "$GITHUB_SHA" \
    "$RUNNER_TEMP/scan-private-input/account.json" "${SCAN_ACCOUNT_SHA:?}"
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

# Only fixed test names and bounded counters leave the disposable runner.
export SCAN_R_RECEIPT_TEST_DIR="$TMPDIR/receipts"
suite=tests/soil_moisture
echo "SCAN receipt serialization"
{
python3 -I -B - "$5" "$6" <<'PY'
import hashlib, pathlib, stat, sys
path = pathlib.Path(sys.argv[1])
info = path.lstat()
assert stat.S_ISREG(info.st_mode) and not info.st_mode & 0o222 and info.st_size == 525
assert hashlib.sha256(path.read_bytes()).hexdigest() == sys.argv[2]
PY
Rscript --vanilla "$suite/test_scan_failure_recording.R" "$SCAN_R_RECEIPT_TEST_DIR" "$5" >"$TMPDIR/receipt.log" 2>&1
python3 -I -B - "$SCAN_R_RECEIPT_TEST_DIR" <<'PY'
import json, pathlib, sys
case = json.loads((pathlib.Path(sys.argv[1]) / "TEST_RESULTS.json").read_bytes())["retained"]
assert case["predicate_on_serialized_account"] is False
assert case["historical_status"] == "BUILDER_EXCEPTION" and case["original_cause"] == "UNESTABLISHED"
assert case["requests"] == 1 and case["body_bytes"] == 0  # Measured only. Consumption remains unknown.
print("SCAN retained account refused, original cause unestablished")
PY
} 2>"$TMPDIR/retained.stderr"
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
def cases(group):
    for item in group:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item.id()

selected = set(cases(suite))
assert sum(name.startswith("test_scan_failure_recording.FailureTests.") for name in selected) >= 13
assert "test_scan_operational.FiniteTests.test_actual_code_pins_ignore_only_data_changes" in selected
assert "test_scan_operational.RenewableTests.test_calendar_year_and_water_year_limits_follow_actual_accounting" in selected
result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
for test, _ in result.errors + result.failures + result.skipped:
    print("Incomplete", test.id()[:160])
print("SCAN tests", result.testsRun, "errors", len(result.errors), "failures", len(result.failures),
      "skipped", len(result.skipped))
if not result.testsRun or not result.wasSuccessful() or result.skipped:
    raise SystemExit(1)
PY
