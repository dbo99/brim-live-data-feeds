"""One-shot Linux package qualification. No observation or publication entry point."""

import hashlib
import os
import select
import shutil
import socket
import socketserver
import subprocess as sp
import tempfile
import textwrap
import threading
from pathlib import Path


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


workflow = Path(".github/workflows/build-cocorahs-daily-precip-feed.yml").read_text()
block = workflow.split("      - name: Install R packages\n", 1)[1].split(
    "        run: |\n", 1)[1].split("\n      - name:", 1)[0]
installer = textwrap.dedent(block)
builder = Path("scripts/build_cocorahs_daily_precip_latest.R").read_text()
load = builder[builder.index("required_pkgs <-"):builder.index('source("scripts/cocorahs_station_name_policy.R"')]
assert digest(workflow.replace(block, "<setup>\n")) == "babea5722b9a4514f9519b4525c0b82bf936d85e17fd20c83b45ac51591c1e2a"
assert digest(installer) == "0a6b1c287a65fe94abcb42668aed4b17cf00b1eeb1896a645618988de3ac57bf"
assert digest(load) == "0bdab6e347ef2e1291029d1e9c28977d3b791e9ede9789741362de10eafd01ee"
print("Outer controls, installer and load block verified", digest(installer), digest(load))


# The package UID can reach only this loopback port. Tunnel TLS without
# terminating it and refuse any destination outside the two approved hosts.
class Tunnel(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(90)
        method, target, _ = self.rfile.readline(1024).split()
        # Posit serves Linux archives via its package service after a redirect.
        if method != b"CONNECT" or target not in (
            b"cloud.r-project.org:443", b"packagemanager.posit.co:443", b"rspm-sync.rstudio.com:443"
        ):
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        while self.rfile.readline(4096).strip():
            pass
        host = target.split(b":")[0].decode()
        with socket.create_connection((host, 443), timeout=30) as remote:
            self.server.connected.add(host)
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            peers = {remote: self.request, self.request: remote}
            while ready := select.select(list(peers), [], [], 120)[0]:
                for src in ready:
                    data = src.recv(65536)
                    if not data:
                        return
                    peers[src].sendall(data)


rspm = os.environ["RSPM"]
assert rspm == "https://packagemanager.posit.co/cran/__linux__/resolute/latest"
rscript = shutil.which("Rscript")
sudo = ["sudo", "-n"]
socketserver.ThreadingTCPServer.request_queue_size = 32
proxy = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Tunnel)
proxy.connected = set()
proxy.daemon_threads = True
port = proxy.server_address[1]
owner = ["-m", "owner", "--uid-owner", "nobody"]
for tool in ("iptables", "ip6tables"):
    sp.run(sudo + [tool, "-I", "OUTPUT", *owner, "-j", "REJECT"], check=True)
sp.run(sudo + ["iptables", "-I", "OUTPUT", *owner, "-o", "lo", "-p", "tcp",
               "-d", "127.0.0.1", "--dport", str(port), "-j", "ACCEPT"], check=True)
threading.Thread(target=proxy.serve_forever, daemon=True).start()
print("Install egress restricted to repository tunnel", rspm)

base = Path(tempfile.mkdtemp(dir="/tmp"))
base.chmod(0o755)
path = "/usr/local/bin:/usr/bin:/bin"
offline = ["unshare", "--net", "--"]


def execute(args, uid, gid, home, extra, online=False):
    env = dict(PATH=path, HOME=home, TMPDIR=home, TZ="UTC", LANG="C.UTF-8", **extra)
    command = sudo + ([] if online else offline) + [
        "setpriv", "--no-new-privs", "--reuid", str(uid), "--regid", str(gid), "--clear-groups",
        "env", "-i", *(f"{k}={v}" for k, v in env.items()), *args]
    result = sp.run(command, cwd=home if uid == "nobody" else None,
                    stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
    print(result.stdout, flush=True)
    result.check_returncode()
    return result.stdout


def r(code, lib, online=False):
    env = dict(R_LIBS_USER=lib, R_LIBS_SITE=lib, MAKEFLAGS="-j2", RSPM=rspm)
    if online:
        env["https_proxy"] = f"http://127.0.0.1:{port}"
    script = base / "phase.R"
    script.write_text(code)
    script.chmod(0o644)
    return execute([rscript, "--vanilla", str(script)], "nobody", "nogroup", lib.parent, env, online)


def library(name):
    lib = base / name / "lib"
    sp.run(sudo + ["install", "-d", "-m", "755", "-o", "nobody", "-g", "nogroup",
                   str(lib.parent), str(lib)], check=True)
    return lib


check = r"""
lib <- Sys.getenv("R_LIBS_USER")
stopifnot(getRversion() == "4.6.1", .libPaths()[1] == lib)
cat(R.version.string, R.version$arch, "R_LIBS_USER", lib, "paths", .libPaths(), "\n")
"""
verify = r"""
stopifnot(length(required_pkgs) == 7L)
for (pkg in required_pkgs) stopifnot(dirname(find.package(pkg)) == lib)
installed <- installed.packages(lib.loc = lib)
for (pkg in rownames(installed)) cat("PACKAGE", pkg, installed[pkg, "Version"], "\n")
archives <- list.files(file.path(tempdir(), "downloaded_packages"), full.names = TRUE)
for (f in archives) cat("ARCHIVE", system2("sha256sum", f, stdout = TRUE), "\n")
cat("Seven loaded from task library\n")
"""
primary = library("primary")
r(check + installer.split("repos <-", 1)[0] + """
stopifnot(!length(list.files(lib)), !any(required_pkgs %in% rownames(installed.packages())))
""", primary)
first = r(check + installer + verify, primary, True)
r(check + load + verify, primary)
repeat = r(check + installer + verify, primary)
assert "Installing from " not in repeat
print("Offline builder load and zero-install repeat passed")

if f"Installing from {rspm}:" not in first:
    # Exercise just one real leaf with the primary unavailable.
    second = library("fallback")
    r(check + """
pkgs <- list.files(file.path(dirname(dirname(lib)), "primary", "lib"), full.names = TRUE)
stopifnot(all(file.copy(pkgs[basename(pkgs) != "readr"], lib, recursive = TRUE)))
stopifnot(!requireNamespace("readr", quietly = TRUE))
""", second)
    controlled = r"""
install.packages <- function(pkgs, repos) {
  if (identical(repos, "https://cloud.r-project.org")) {
    stopifnot(identical(pkgs, "readr"))
    message("Controlled primary unavailability for readr")
    return(invisible(NULL))
  }
  utils::install.packages(pkgs, repos = repos)
}
"""
    proof = r(check + controlled + installer + verify, second, True)
    assert f"Installing from {rspm}: readr" in proof
    r(check + load, second)
assert "packagemanager.posit.co" in proxy.connected
print("Real package origins", sorted(proxy.connected))
proxy.shutdown()

tests = """
import hashlib, pathlib, socket, sys, unittest
assert [s for _, s in socket.if_nameindex()] == ['lo']
sys.path.insert(0, str(pathlib.Path('tests').resolve()))
import test_r_setup_hardening as t
wf = t.WORKFLOWS / 'build-cocorahs-daily-precip-feed.yml'
pin = hashlib.sha256(t.normalized_workflow_text(wf).encode()).hexdigest()
assert pin == t.EXPECTED_NORMALIZED_WORKFLOW_SHA256[wf.name]
print('Offline normalized control', pin)
suite = unittest.defaultTestLoader.loadTestsFromTestCase(t.CoCoRaHSSetupTests)
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.testsRun == 1 and result.wasSuccessful() and not result.skipped
"""
execute(["python3", "-IBc", tests], os.getuid(), os.getgid(), tempfile.mkdtemp(dir="/tmp"), {})
print("CoCoRaHS package qualification passed")
