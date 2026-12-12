"""Run the CDEC protocol for exactly one collector. Deployment supplies process isolation."""
import os
from pathlib import Path
import select
import subprocess
import tempfile

from cdec_session import Session


def run_collector(store, owner, command, child_env, *, pipe_root=None, pipe_group=None, clock=None, failed_exit=None, component_exit=None, **popen):
    """No credentials are copied from the supervisor environment into the child.

    The deployment launcher must separately enforce credential/process isolation.
    A child exit, signal, lost pipe or failed write never releases ownership.
    """
    session = Session(store, owner, **({"clock": clock} if clock is not None else {}))
    with tempfile.TemporaryDirectory(dir=pipe_root) as directory:
        endpoints = [Path(directory) / n for n in ("request", "reply")]
        for p in endpoints:
            os.mkfifo(p, 0o600)
        if pipe_group is not None:
            # The deployment launcher places the isolated R uid in this one job group.
            # Only the supervisor can replace paths or read requests/write replies.
            os.chown(directory, -1, pipe_group)
            os.chmod(directory, 0o710)
            for path, mode in zip(endpoints, (0o620, 0o640)):
                os.chown(path, -1, pipe_group)
                os.chmod(path, mode)
        # RDWR avoids blocking if the builder never reaches its CDEC phase.
        q = os.open(endpoints[0], os.O_RDWR | os.O_NONBLOCK)
        a = os.open(endpoints[1], os.O_RDWR | os.O_NONBLOCK)
        try:
            with subprocess.Popen(command, env=dict(child_env, BRIM_CDEC_CONTROL_DIR=directory),
                                  close_fds=True, **popen) as child:
                buffer = b""
                while child.poll() is None:
                    if not select.select([q], [], [], 0.1)[0]:
                        continue
                    buffer += os.read(q, 8192)
                    if b"\n" not in buffer:
                        if len(buffer) >= 8192:
                            session.closed = True
                            child.terminate()
                        continue
                    line, buffer = buffer.split(b"\n", 1)
                    if buffer:  # Each operation must wait for its own acknowledgement.
                        session.closed = True
                    os.write(a, session.message(line))
                unresolved = session.ticket is not None and not session.finished
                rc = child.returncode or int(session.failed or unresolved)
                if component_exit and child.returncode == 74:
                    # The child signals completed scientific staging. Only the supervisor
                    # can close the metered ledger and bind it to the actual files.
                    component_exit(session)
                    return 0
                if failed_exit and 0 < child.returncode < 128:
                    failed_exit(session, rc)
                return rc
        finally:
            os.close(q)
            os.close(a)
