"""One disposable Ubuntu comparison using the released CDEC isolation and R fixture."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from cdec_backoff import CLEAR, Hold, check, claim, response_hold
from cdec_supervise import run_collector

BASE = "a031406052046fb3368d69bd6e9383683dc73a7e"
LAUNCHER = "scripts/cdec_linux_child.py"
DIGESTS = {
    "original": "72a2fa2292d0b8f406f02c943ddee395de68122ac21e17c26d8807f83a371088",
    "corrected": "7400646ba859663c462a0e8e75a5bbb5cb708acfec153cd45ee0ddbc4e2dfc65",
}
NOW = 1800000000  # Synthetic receipt clock. The comparison performs no live transfer.
OWNER = dict(feed="swe", run=1, attempt=1, job=1, source=BASE)
ROUTE = "/dynamicapp/req/JSONDataServlet"

# Insert diagnostics between the genuine R smoke and the original fixture invocation.
# The launcher still runs all its namespace, uid, capability and mount assertions.
GUEST = """
def need(value, stage):
    if not value:
        sys.exit('comparison refused at ' + stage)

def child(*args):
    return subprocess.run(args, capture_output=True, timeout=20)

locator = Path('/usr/bin/which')
alternate = Path('/etc/alternatives/which')
target = '/usr/bin/which.debianutils'
need(child('/bin/sh', '-c', 'exit 0').returncode == 0, 'shell')
need(child('/usr/bin/uname', '-s').stdout.strip() == b'Linux', 'uname')
resolved = child(target, 'uname')
need(resolved.returncode == 0 and Path(os.fsdecode(resolved.stdout.strip())).resolve() == Path('/usr/bin/uname'), 'locator target')
need(locator.is_symlink(), 'command link')
lookup = 'stopifnot(normalizePath(unname(Sys.which("uname")), mustWork=TRUE) == "/usr/bin/uname", requireNamespace("utils",quietly=TRUE), requireNamespace("stats",quietly=TRUE))'
if arm == 'original':
    need(not os.path.lexists(alternate) and locator.resolve() == alternate, 'original link')
    try:
        child(str(locator), 'uname')
    except FileNotFoundError as exc:
        need(exc.errno == 2, 'locator errno')
    else:
        sys.exit('comparison refused at expected missing executable')
    r = child(str(runtime), '--vanilla', '-e', lookup)
    need(r.returncode != 0 and b'error in running command' in r.stderr, 'R command lookup')
    trace = Path('/tmp/fixture-requests')
    fixture = child(str(runtime), '--vanilla', '/fixture.R', 'swe-refuse', str(trace))
    need(fixture.returncode != 0 and not trace.exists() and all(fragment in fixture.stderr for fragment in
         (b'.onLoad failed', b'utils', b'system(paste(which', b'error in running command')), 'original R fixture signature')
    sys.exit(76)
need(alternate.is_symlink() and locator.resolve(strict=True) == alternate.resolve(strict=True) == Path(target), 'corrected link')
need(child(str(locator), 'uname').stdout.strip() == resolved.stdout.strip(), 'corrected command lookup')
need(child(str(runtime), '--vanilla', '-e', lookup).returncode == 0, 'R lookup and namespaces')
"""


def guest(arm):
    data = Path(os.environ["CDEC_COMPARE_LAUNCHER"]).read_bytes()
    check(hashlib.sha256(data).hexdigest() == DIGESTS[arm], "Launcher hash mismatch")
    launcher = types.ModuleType("verified_launcher")
    exec(compile(data, LAUNCHER, "exec"), launcher.__dict__)
    command = launcher.options(os.environ, "proof")
    trace = "trace = Path('/tmp/fixture-requests')"
    check(command[-2] == launcher.PROBE and launcher.PROBE.count(trace) == 1, "Unexpected proof entry point")
    command[-2] = launcher.PROBE.replace(trace, f"arm = {arm!r}\n" + GUEST + "\n" + trace)
    os.execv(command[0], command)


class FixtureStore:
    """Process-local revision history for the existing FIFO supervisor."""
    def __init__(self):
        self.history = [CLEAR.copy()]

    def tip(self):
        return len(self.history) - 1

    def read(self):
        return self.tip(), self.history[-1]

    def replace(self, previous, record):
        check(previous == self.tip(), "Stale fixture revision")
        self.history.append(record.copy())
        return self.tip()


def verify(arm, status, store):
    if arm == "original":
        check(status == 76 and store.history == [CLEAR], "Original failure was not reproduced before spending")
        return
    held = response_hold(OWNER, ROUTE, 429, [("retry-after", "60")], NOW)
    owned = dict(scope=CLEAR["scope"], state="owned", owner=OWNER)
    check(status == 75 and store.history == [CLEAR, owned, held], "Corrected fixture or refusal receipt differs")
    other = dict(OWNER, feed="reservoir", job=2)
    try:
        claim(store, other, NOW + 59)
    except Hold:
        pass
    else:
        raise Hold("Unexpired fixture hold admitted a second owner")
    check(store.read() == (2, held) and claim(store, other, NOW + 60) == 3, "Fixture expiry differs")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def compare():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    head = git("rev-parse", "HEAD").decode().strip()
    check(head == os.environ["GITHUB_SHA"] == event["inputs"]["reviewed_sha"]
          and git("rev-list", "--parents", "-n", "1", head).decode().split() == [head, BASE],
          "Unreviewed source or parent")
    checkout = ROOT / "tests/cdec_backoff"
    r = shutil.which("Rscript")
    check(r is not None, "Rscript unavailable")
    expr = 'stopifnot(as.character(getRversion()) == "4.6.1"); cat(normalizePath(find.package("jsonlite"),mustWork=TRUE))'
    library = Path(subprocess.check_output([r, "--vanilla", "-e", expr], text=True, timeout=15)).parent
    target = Path("/usr/bin/which.debianutils")
    check(not target.is_symlink() and target.is_file() and os.access(target, os.X_OK)
          and Path("/etc/alternatives/which").is_symlink()
          and Path("/usr/bin/which").resolve(strict=True) == Path("/etc/alternatives/which").resolve(strict=True) == target,
          "Unexpected Ubuntu host command locator")
    print("Ubuntu host command locator verified", os.getenv("ImageVersion"), flush=True)
    with tempfile.TemporaryDirectory() as folder, tempfile.NamedTemporaryFile() as canary:
        original = Path(folder) / "original.py"
        original.write_bytes(git("show", BASE + ":" + LAUNCHER))
        for arm, source in (("original", original), ("corrected", ROOT / LAUNCHER)):
            store = FixtureStore()
            env = dict(PATH="/usr/bin:/bin", CDEC_RSCRIPT=r, CDEC_RLIB=str(library),
                       CDEC_CANARY_PATH=canary.name, CDEC_SRC=str(checkout / "live-fixture"),
                       CDEC_FIXTURE_DRIVER=str(checkout / "driver.R"), CDEC_COMPARE_LAUNCHER=str(source))
            print("Starting isolated " + arm + " R fixture", flush=True)
            status = run_collector(store, OWNER, [sys.executable, "-I", __file__, arm], env,
                                   pipe_group=os.getgid(), clock=lambda: NOW)
            verify(arm, status, store)
            print(arm + (" reproduced the utils failure before any transfer" if arm == "original" else
                         " completed R lookup, native smoke, one synthetic 429 and cross-feed expiry"), flush=True)


if __name__ == "__main__":
    if not sys.argv[1:]:
        compare()
    elif len(sys.argv) == 2 and sys.argv[1] in DIGESTS:
        guest(sys.argv[1])
    else:
        sys.exit("Unexpected diagnostic invocation")
