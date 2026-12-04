import os
import signal
import subprocess
import time
from typing import List, Tuple

from . import procs as P
from .detect import Candidate


def _same(pid: int, start: str) -> bool:
    for p in P.list_procs():
        if p.pid == pid:
            return p.start == start
    return False


def _alive(pid: int) -> bool:
    if P.IS_WIN:
        return any(p.pid == pid for p in P.list_procs())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie that nobody has reaped still "exists"; treat state Z as dead
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def kill_candidate(c: Candidate, grace: float = 5.0) -> Tuple[bool, str]:
    """Stop the process and its children. Re-checks identity first so a recycled PID is never hit."""
    if not _same(c.proc.pid, c.proc.start):
        return False, "already gone or PID reused, skipped"
    targets = [c.proc] + c.children
    # re-verify each child belongs to the same start time snapshot
    live = {p.pid: p for p in P.list_procs()}
    targets = [t for t in targets if t.pid in live and live[t.pid].start == t.start]
    if P.IS_WIN:
        subprocess.run(["taskkill", "/PID", str(c.proc.pid), "/T"], capture_output=True)
        time.sleep(min(grace, 3))
        if _alive(c.proc.pid):
            subprocess.run(["taskkill", "/PID", str(c.proc.pid), "/T", "/F"], capture_output=True)
        return (not _alive(c.proc.pid)), "stopped"
    for t in targets:                       # parent first, then children
        try:
            os.kill(t.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    end = time.time() + grace
    while time.time() < end and any(_alive(t.pid) for t in targets):
        time.sleep(0.1)
    forced = False
    for t in targets:
        if _alive(t.pid) and _same(t.pid, t.start):
            try:
                os.kill(t.pid, signal.SIGKILL)
                forced = True
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(0.2)
    ok = not any(_alive(t.pid) for t in targets)
    return ok, ("stopped (force)" if forced else "stopped")
