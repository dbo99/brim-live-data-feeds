"""Linux launch boundary for the existing R supervisor and its network-denied proof."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import sysconfig
import tempfile

from cdec_backoff import check

SCRIPTS = {"swe":"build_snow_pillow_latest.R","reservoir":"build_cdec_reservoir_latest.R"}
ISOLATION_CHECK = """
import os, sys
from pathlib import Path
uid = os.geteuid()
status = Path('/proc/self/status').read_text().splitlines()
assert uid == 65534 and 'NoNewPrivs:\\t1' in status
assert not any(k in os.environ for k in ('GH_TOKEN','ACTIONS_RUNTIME_TOKEN','GITHUB_OUTPUT','GITHUB_ENV'))
assert not Path('/run/docker.sock').exists() and not Path('/home/runner').exists()
assert not Path(os.environ['CDEC_CANARY_PATH']).exists()
assert not os.getgroups()
for cap in ('CapEff:', 'CapPrm:', 'CapInh:', 'CapBnd:', 'CapAmb:'):
    assert int(next(s.split()[1] for s in status if s.startswith(cap)), 16) == 0
for ns in ('pid', 'ipc', 'uts', 'net'):
    assert str(Path('/proc/self/ns', ns).readlink()) != os.environ['CDEC_PARENT_' + ns.upper()]
assert {line.split(':', 1)[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]} == {'lo'}
"""

PROBE = ISOLATION_CHECK + """
# This saved fixture calls the actual SWE transport. It cannot make an IP request.
import subprocess
runtime = Path(sys.argv[1])
for parent in (*runtime.parents, Path('/build/scripts'), Path('/rlib'), Path('/etc/ssl')):
    if not os.access(parent, os.X_OK):
        sys.exit("CDEC proof: runtime directory traversal denied")
flags = os.statvfs(runtime).f_flag
if not flags & os.ST_RDONLY or flags & os.ST_NOEXEC or not os.access(runtime, os.X_OK):
    sys.exit("CDEC proof: Rscript mount or executable permission refused")
if not os.statvfs('/rlib').f_flag & os.ST_RDONLY:
    sys.exit("CDEC proof: package library is not read-only")
# Starting R exercises the ELF loader, libR, and the packages' native libraries
# under the final uid and mount namespace, before any fixture request.
smoke = ('stopifnot(drop(crossprod(matrix(c(3, 4)))) == 25, '
         'isTRUE(all.equal(La.svd(diag(c(2, 1)))$d, c(2, 1))), '
         'nzchar(curl::curl_version()$version), jsonlite::toJSON(1L, auto_unbox=TRUE) == "1")')
subprocess.run([runtime, '--vanilla', '-e', smoke], check=True, timeout=15)
trace = Path('/tmp/fixture-requests')
result = subprocess.run([sys.argv[1], '--vanilla', '/fixture.R', 'swe-refuse', str(trace)])
assert result.returncode != 0
assert trace.read_text().splitlines() == ['https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?fixture']
sys.exit(75)
"""


def sandbox(ipc):
    cmd = ["/usr/bin/sudo","-n","--","/usr/bin/bwrap","--die-with-parent","--new-session",
           "--unshare-pid","--unshare-ipc","--unshare-uts","--cap-drop","ALL",
           "--cap-add","CAP_SETUID","--cap-add","CAP_SETGID","--cap-add","CAP_SETPCAP","--clearenv",
           "--ro-bind","/usr","/usr","--symlink","usr/bin","/bin","--symlink","usr/lib","/lib",
           "--dev","/dev","--proc","/proc","--perms","01777","--tmpfs","/tmp","--ro-bind",str(ipc),"/ipc"]
    if Path("/lib64").exists():
        cmd += ["--symlink","usr/lib64","/lib64"]
    return cmd


def proof_network(cmd, values, canary):
    cmd.append("--unshare-net")
    values["CDEC_CANARY_PATH"] = canary
    for ns in ("pid", "ipc", "uts", "net"):
        values["CDEC_PARENT_" + ns.upper()] = str(Path("/proc/self/ns", ns).readlink())


def math_library_links():
    # /usr is already mounted read-only. Reproduce only the three runtime
    # aliases that Noble selects through /etc/alternatives, never the host tree.
    multiarch = sysconfig.get_config_var("MULTIARCH")
    library = Path("/usr/lib") / multiarch
    args = []
    for soname in ("libblas.so.3", "liblapack.so.3", "libopenblas.so.0"):
        alias = Path("/etc/alternatives") / f"{soname}-{multiarch}"
        if alias.is_symlink():
            target = alias.resolve(strict=True)
            check(target.is_relative_to(library) and target.is_file(),
                  "Unexpected system math library target")
            args.extend(("--symlink", str(target), str(alias)))
    return args


def options(env, kind):
    ipc = Path(env["BRIM_CDEC_CONTROL_DIR"])
    check(ipc.is_absolute() and all(stat.S_ISFIFO((ipc/n).lstat().st_mode) for n in ("request","reply")),
          "Missing directional FIFOs")
    cmd = sandbox(ipc)
    # Implicit bind parents on Noble can be root-only. These are empty guest
    # directories; the child still sees only the individual mounts and links.
    cmd += ["--dir", "/opt", "--dir", "/build", "--dir", "/etc/ssl", "--dir", "/etc/alternatives"]
    cmd += math_library_links()
    # Noble installs the R command locator through one alternatives link.
    # Only reproduce the reviewed lookup when this host selected that target.
    locator = Path("/usr/bin/which")
    alternative = Path("/etc/alternatives/which")
    target = Path("/usr/bin/which.debianutils")
    if alternative.is_symlink():
        check(not target.is_symlink() and target.is_file() and os.access(target, os.X_OK)
              and locator.resolve(strict=True) == alternative.resolve(strict=True) == target,
              "Unsupported system command locator")
        cmd += ["--symlink", str(target), str(alternative)]
    values = {"HOME":"/tmp","TMPDIR":"/tmp","BRIM_CDEC_CONTROL_DIR":"/ipc","LANG":"C.UTF-8"}
    src = Path(env["CDEC_SRC"]).resolve(strict=True)
    runtime = Path(env["CDEC_RSCRIPT"]).resolve(strict=True)
    check(runtime.is_relative_to("/opt/R") or runtime.is_relative_to("/usr"),
          "Unverified Linux R installation")
    cmd += ["--ro-bind",str(src/"scripts"),"/build/scripts","--chdir","/build"]
    if Path("/opt/R").is_dir():
        cmd += ["--ro-bind","/opt/R","/opt/R"]
    for name in ("ssl/certs","resolv.conf","hosts","nsswitch.conf","localtime","ld.so.cache","R"):
        f = Path("/etc")/name
        if f.exists():
            cmd += ["--ro-bind",str(f.resolve()),str(f)]
    library = Path(env["CDEC_RLIB"]).resolve(strict=True)
    check(library.is_dir() and library != Path("/") and (library/"jsonlite"/"DESCRIPTION").is_file(),
          "Expected an installed R library")
    cmd += ["--ro-bind",str(library),"/rlib"]
    values.update(R_LIBS_USER="/rlib",GITHUB_WORKSPACE="/build",GITHUB_ACTIONS="true",
                  SNOW_PILLOW_BOUNDED_HTTP="true",TZ="America/Los_Angeles")
    if kind in SCRIPTS:
        if kind == "swe":
            values["SNOW_PILLOW_FETCH_END_DATE"] = env["SNOW_PILLOW_FETCH_END_DATE"]
            check(env["SWE_CDEC_ACTIVITY"] in ("skip", "allowed"), "Missing SWE provider decision")
            values["SWE_CDEC_ACTIVITY"] = env["SWE_CDEC_ACTIVITY"]
        output = Path(env["CDEC_OUT"]).resolve(strict=True)
        cmd += ["--dir", "/build/data", "--dir", "/build/docs"]
        cmd += ["--ro-bind",str(src/"data/input"),"/build/data/input","--bind",str(output),"/build/docs/data"]
        program = [str(runtime),"--vanilla","/build/scripts/" + SCRIPTS[kind]]
    else:
        check(kind == "proof","Unsupported child")
        cmd += ["--ro-bind",str(Path(env["CDEC_FIXTURE_DRIVER"]).resolve(strict=True)),"/fixture.R"]
        proof_network(cmd, values, env["CDEC_CANARY_PATH"])
        program = ["/usr/bin/python3","-I","-c",PROBE,str(runtime)]
    return child_command(cmd, values, program)


def child_command(cmd, values, program):
    values["PATH"] = "/usr/bin:/bin"
    for name, value in values.items():
        cmd.extend(("--setenv",name,value))
    return cmd + ["--","/usr/bin/setpriv","--reuid=65534","--regid="+str(os.getgid()),"--clear-groups",
                  "--no-new-privs","--bounding-set=-all","--inh-caps=-all","--ambient-caps=-all","--"] + program


if __name__ == "__main__":
    if sys.argv[1:] == ["check-proof-isolation"]:
        # Use the same namespace and privilege boundary before the lengthy R setup.
        with tempfile.TemporaryDirectory() as directory, tempfile.NamedTemporaryFile() as canary:
            ipc = Path(directory)
            for name in ("request", "reply"):
                os.mkfifo(ipc / name, 0o600)
            cmd = sandbox(ipc)
            values = {}
            proof_network(cmd, values, canary.name)
            probe = child_command(cmd, values, ["/usr/bin/python3", "-I", "-c", ISOLATION_CHECK])
            try:
                result = subprocess.run(probe, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                sys.exit("CDEC isolation preflight could not complete")
            if result.returncode:
                sys.exit("CDEC isolation preflight failed")
        sys.exit(0)
    arg = options(os.environ,sys.argv[1])
    os.execv(arg[0],arg)
