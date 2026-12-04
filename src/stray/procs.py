"""Process listing for Linux, macOS and Windows using only the standard library."""
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


@dataclass
class Proc:
    pid: int
    ppid: int
    uid: int          # -1 on Windows
    user: str
    rss: int          # bytes
    age: int          # seconds
    start: str        # opaque start-time token, used to re-verify identity before a kill
    has_tty: bool
    cmd: str          # full command line
    name: str
    cwd: Optional[str] = None
    ports: List[int] = field(default_factory=list)


def _parse_etime(s: str) -> int:
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [int(x) for x in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts
    return days * 86400 + h * 3600 + m * 60 + sec


def _list_unix() -> List[Proc]:
    out = subprocess.run(
        ["ps", "-axww", "-o", "pid=,ppid=,uid=,user=,rss=,etime=,lstart=,tty=,command="],
        capture_output=True, text=True, check=True).stdout
    rx = re.compile(
        r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\d+)\s+(\S+)\s+"
        r"(\w{3}\s+\w{3}\s+\d+\s+[\d:]+\s+\d{4})\s+(\S+)\s+(.*)$")
    procs = []
    for line in out.splitlines():
        m = rx.match(line)
        if not m:
            continue
        pid, ppid, uid, user, rss, et, lstart, tty, cmd = m.groups()
        try:
            age = _parse_etime(et)
        except ValueError:
            continue
        procs.append(Proc(int(pid), int(ppid), int(uid), user, int(rss) * 1024, age,
                          lstart, tty not in ("?", "??", "-"), cmd,
                          os.path.basename(cmd.split(" ")[0])))
    return procs


def _list_windows() -> List[Proc]:
    ps = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,"
          "WorkingSetSize,CreationDate,CommandLine,Name | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                         capture_output=True, text=True, check=True).stdout
    data = json.loads(out or "[]")
    if isinstance(data, dict):
        data = [data]
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    procs = []
    for d in data:
        created = d.get("CreationDate") or ""
        m = re.search(r"Date\((\d+)\)", str(created))
        age = 0
        if m:
            age = int(now.timestamp() - int(m.group(1)) / 1000)
        procs.append(Proc(int(d["ProcessId"]), int(d["ParentProcessId"] or 0), -1,
                          os.environ.get("USERNAME", ""), int(d.get("WorkingSetSize") or 0),
                          age, str(created), False,
                          d.get("CommandLine") or d.get("Name") or "", d.get("Name") or ""))
    return procs


def list_procs() -> List[Proc]:
    procs = _list_windows() if IS_WIN else _list_unix()
    return procs


def fill_cwd(procs: List[Proc]) -> None:
    """Best-effort working directory for the given processes."""
    if IS_WIN:
        return
    need = []
    for p in procs:
        try:
            p.cwd = os.readlink("/proc/%d/cwd" % p.pid)
        except OSError:
            need.append(p)
    if need and IS_MAC:
        try:
            out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fn", "-p",
                                  ",".join(str(p.pid) for p in need)],
                                 capture_output=True, text=True).stdout
        except OSError:
            return
        cur = None
        by = {p.pid: p for p in need}
        for line in out.splitlines():
            if line.startswith("p"):
                cur = by.get(int(line[1:]))
            elif line.startswith("n") and cur:
                cur.cwd = line[1:]


def fill_ports(procs: List[Proc]) -> None:
    """Best-effort listening TCP ports per pid."""
    by = {p.pid: p for p in procs}
    if not by:
        return
    try:
        if IS_WIN:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
            for line in out.splitlines():
                f = line.split()
                if len(f) >= 5 and f[3] == "LISTENING" and f[-1].isdigit() and int(f[-1]) in by:
                    by[int(f[-1])].ports.append(int(f[1].rsplit(":", 1)[1]))
        elif IS_MAC:
            out = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"],
                                 capture_output=True, text=True).stdout
            cur = None
            for line in out.splitlines():
                if line.startswith("p"):
                    cur = by.get(int(line[1:]))
                elif line.startswith("n") and cur:
                    cur.ports.append(int(line.rsplit(":", 1)[1]))
        else:
            out = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True).stdout
            for line in out.splitlines():
                m = re.search(r":(\d+)\s", line)
                for pid in re.findall(r"pid=(\d+)", line):
                    if m and int(pid) in by:
                        by[int(pid)].ports.append(int(m.group(1)))
    except OSError:
        pass
    for p in procs:
        p.ports = sorted(set(p.ports))
