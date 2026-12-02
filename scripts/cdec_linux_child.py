"""Linux launch boundary for the existing R supervisor and its network-denied proof."""
import os
from pathlib import Path
import stat
import sys

from cdec_backoff import check

SCRIPTS = {"swe":"build_snow_pillow_latest.R","reservoir":"build_cdec_reservoir_latest.R"}
PROBE = """
import os, sys
from pathlib import Path
uid = os.geteuid()
status = Path('/proc/self/status').read_text().splitlines()
assert uid == 65534 and 'NoNewPrivs:\\t1' in status
assert not any(k in os.environ for k in ('GH_TOKEN','ACTIONS_RUNTIME_TOKEN','GITHUB_OUTPUT','GITHUB_ENV'))
assert not Path('/run/docker.sock').exists() and not Path('/home/runner').exists()
assert not Path(os.environ['CDEC_CANARY_PATH']).exists()
assert int(next(s.split()[1] for s in status if s.startswith('CapEff:')),16) == 0
assert Path('/proc/self/ns/net').readlink().as_posix() != os.environ['CDEC_PARENT_NET']
assert Path('/proc/self/ns/pid').readlink().as_posix() != os.environ['CDEC_PARENT_PID']
assert {p.name for p in Path('/sys/class/net').glob('*')} <= {'lo'}
# This saved fixture calls the actual SWE transport. It cannot make an IP request.
import subprocess
trace = Path('/tmp/fixture-requests')
result = subprocess.run([sys.argv[1], '--vanilla', '/fixture.R', 'swe-refuse', str(trace)])
assert result.returncode != 0
assert trace.read_text().splitlines() == ['https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?fixture']
sys.exit(75)
"""


def options(env, kind):
    ipc = Path(env["BRIM_CDEC_CONTROL_DIR"])
    check(ipc.is_absolute() and all(stat.S_ISFIFO((ipc/n).lstat().st_mode) for n in ("request","reply")),
          "Missing directional FIFOs")
    gid = os.getgid()
    cmd = ["/usr/bin/sudo","-n","--","/usr/bin/bwrap","--die-with-parent","--new-session",
           "--unshare-pid","--unshare-ipc","--unshare-uts","--cap-drop","ALL",
           "--cap-add","CAP_SETUID","--cap-add","CAP_SETGID","--cap-add","CAP_SETPCAP","--clearenv",
           "--ro-bind","/usr","/usr","--symlink","usr/bin","/bin","--symlink","usr/lib","/lib",
           "--dev","/dev","--proc","/proc","--perms","01777","--tmpfs","/tmp","--ro-bind",str(ipc),"/ipc"]
    if Path("/lib64").exists():
        cmd += ["--symlink","usr/lib64","/lib64"]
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
        output = Path(env["CDEC_OUT"]).resolve(strict=True)
        cmd += ["--ro-bind",str(src/"data/input"),"/build/data/input","--bind",str(output),"/build/docs/data"]
        program = [str(runtime),"--vanilla","/build/scripts/" + SCRIPTS[kind]]
    else:
        check(kind == "proof","Unsupported child")
        cmd += ["--unshare-net","--ro-bind",str(Path(env["CDEC_FIXTURE_DRIVER"]).resolve(strict=True)),"/fixture.R"]
        values.update(CDEC_CANARY_PATH=env["CDEC_CANARY_PATH"],CDEC_PARENT_NET=str(Path("/proc/self/ns/net").readlink()),
                      CDEC_PARENT_PID=str(Path("/proc/self/ns/pid").readlink()))
        program = ["/usr/bin/python3","-I","-c",PROBE,str(runtime)]
    values["PATH"] = "/usr/bin:/bin"
    for name, value in values.items():
        cmd.extend(("--setenv",name,value))
    return cmd + ["--","/usr/bin/setpriv","--reuid=65534","--regid="+str(gid),"--clear-groups",
                  "--no-new-privs","--bounding-set=-all","--inh-caps=-all","--ambient-caps=-all","--"] + program


if __name__ == "__main__":
    arg = options(os.environ,sys.argv[1])
    os.execv(arg[0],arg)
