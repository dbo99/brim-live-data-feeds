"""Selected existing suites only. Run in a network namespace without runner credentials."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys


def check(name, argv, *patterns):
    result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=330)
    log = result.stdout.decode(errors="replace")
    found = [re.search(p, log) for p in patterns]
    if result.returncode or not all(found) or "skipped=" in log:
        # Never dump exception messages, raw activity or runner environment.
        print("FAIL", name, result.returncode, hashlib.sha256(result.stdout).hexdigest(),
              re.findall(r"^(?:FAIL|ERROR): (test_\w+)", log, re.M)[:6])
        sys.exit(1)
    print("PASS", name, *[v[0] for v in found], flush=True)
    return log


def swe():
    suite = """import sys,unittest
sys.path[:0]=["tests","tests/cdec_backoff"]
names=[
    "test_snow_pillow_daily.DailySlot",
    "test_snow_pillow_daily.ActiveInventory",
    "test_snow_pillow_daily.GenerationChain",
    "test_snow_pillow_daily.FailureAccounting.test_clearance_absent_scheduled_parent_and_queue_identity",
    "test_snow_pillow_daily.FailureAccounting.test_charged_failure_requires_unambiguous_evidence",
    "test_snow_pillow_daily.FailureAccounting.test_authentic_receipt_identity_completeness_and_backoff",
    "test_snow_pillow_daily.FailureAccounting.test_spent_day_keeps_last_published_generation",
    "test_failed_recovery.FailureRecovery.test_terminal_source_transition_requires_full_reviewed_closure",
    "test_failed_recovery.FailureRecovery.test_pr130_terminal_readback_keeps_owner_ticket_and_parent_checks",
    "test_failed_recovery.FailureRecovery.test_source_identity_proves_legacy_absence_and_rejects_incomplete_trees",
    "test_failed_recovery.FailureRecovery.test_cancelled_reservoir_requires_matching_phase_and_terminal",
    "test_failed_recovery.FailureRecovery.test_accounting_child_cannot_grant_access",
    "test_failed_recovery.FailureRecovery.test_no_unknown_directive_resolution_from_receipt_alone"
]
suite=unittest.defaultTestLoader.loadTestsFromNames(names)
result=unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful() or bool(result.skipped))"""
    check("SWE gate, real fixture Git and receipts, PR130 terminal", [sys.executable, "-IB", "-c", suite],
          "test_overnight_no_work_and_successor_history", "test_published_evening_then_late_duplicate_requires_complete_readback",
          "test_spent_day_keeps_last_published_generation", "test_pr130_terminal_readback_keeps_owner_ticket_and_parent_checks",
          "Ran 45 tests", r"(?m)^OK$")


if __name__ == "__main__":
    assert sys.platform == "linux" and os.getuid() != 0
    assert [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]] == ["lo"]
    assert not any("TOKEN" in x or x.startswith("GITHUB_") for x in os.environ)
    check("nested runtime", ["Rscript", "--vanilla", "-e",
          'cat(as.character(getRversion()));stopifnot(getRversion()=="4.6.1")'], r"4\.6\.1")
    assert sys.argv[1:] == ["swe"]
    swe()
