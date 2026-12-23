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


def nbm():
    check("exact", [sys.executable, "-IB", "tests/test_nbm_qpf_numeric_reference.py"],
          "accepted payload SHA-256 b26d0a04d33c0ccc6d9d4143f136fa3b5d7f7907bc9980e2483f60c19b0f2c14",
          "neighbours, ties, zero, range, nonfinite, overflow, row order and gzip round trip",
          r"196609 values, overflow 1 exact ties by lower parity \[267, 265\]",
          "31672 of which old guard accepted 3772 unchanged accepted codes 156692")
    src = Path("tests/test_nbm_qpf.R").read_text()
    part = (src[src.index("source(file.path"):src.index("clone_value <-")] +
            src[src.index("image_root <-"):src.index("reference_png <-")] +
            src[src.index("numeric_fixture <-"):src.index("zero_png <-")])
    part += """
    prior <- as.integer(round(as.vector(t(image_mm)) / 25.4 / 0.001))
    prior[is.na(prior)] <- 65535L
    stopifnot(identical(prior, qpf_numeric_raw(image_mm)$stored), checks == 4L)
    cat("PASS 4 existing checks and identical nonboundary payload\\n")
    """
    check("numeric", ["Rscript", "--vanilla", "-e", part],
          "PASS 4 existing checks and identical nonboundary payload")


def cdec():
    check("connected", [sys.executable, "-IB", "tests/cdec_backoff/test_failed_recovery.py"],
          "Ran 34 tests", r"(?m)^OK$")
    suite = """import sys, unittest
sys.path[:0]=['tests','tests/cdec_backoff']
suite=unittest.defaultTestLoader.loadTestsFromNames(['test_swe_component_accounting',
    'test_swe_provider_isolation','test_snow_pillow_daily.DailySlot',
    'test_snow_pillow_daily.FailureAccounting','test_swe410_manual'])
sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())"""
    check("affected", [sys.executable, "-IB", "-c", suite], "Ran 37 tests", r"(?m)^OK$")
    carry()


def carry():
    out = check("carry", ["Rscript", "--vanilla", "tests/test_snow_pillow_partial_refresh.R"],
                "All deterministic snow partial-refresh tests passed")
    assert len(re.findall("^PASS:", out, re.M)) == 26
    print("PASS 26 carry-forward cases")


if __name__ == "__main__":
    assert sys.platform == "linux" and os.getuid() != 0
    assert [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]] == ["lo"]
    assert not any("TOKEN" in x or x.startswith("GITHUB_") for x in os.environ)
    check("nested runtime", ["Rscript", "--vanilla", "-e",
          'cat(as.character(getRversion()));stopifnot(getRversion()=="4.6.1")'], r"4\.6\.1")
    {"collector": cdec, "nbm": nbm, "carry": carry}[sys.argv[1]]()
