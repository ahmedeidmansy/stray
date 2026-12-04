import argparse
import json
import os
import sys
from typing import List

from . import __version__, procs as P
from .detect import Candidate, scan
from .kill import kill_candidate


def fmt_bytes(n: int) -> str:
    for unit, div in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= div:
            return "%.1f %s" % (n / div, unit) if unit == "GB" else "%d %s" % (n / div, unit)
    return "%d B" % n


def fmt_age(s: int) -> str:
    if s >= 86400:
        return "%dd%dh" % (s // 86400, s % 86400 // 3600)
    if s >= 3600:
        return "%dh%dm" % (s // 3600, s % 3600 // 60)
    return "%dm" % (s // 60)


def short(cmd: str, n: int = 70) -> str:
    return cmd if len(cmd) <= n else cmd[: n - 3] + "..."


def home_rel(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home) else path


def headline(cands: List[Candidate]) -> str:
    eligible = [c for c in cands if not c.skip]
    n = sum(1 + len(c.children) for c in eligible)
    mem = sum(c.rss_total for c in eligible)
    if not eligible:
        return "stray: nothing stale found. Clean."
    return "stray: %s held by %d dead process%s across %d project%s" % (
        fmt_bytes(mem), n, "" if n == 1 else "es",
        len({c.project for c in eligible}), "" if len({c.project for c in eligible}) == 1 else "s")


def print_report(cands: List[Candidate], verbose: bool) -> None:
    print(headline(cands))
    if not cands:
        return
    by_proj = {}
    for c in cands:
        by_proj.setdefault(c.project, []).append(c)
    for proj, items in sorted(by_proj.items(), key=lambda kv: -sum(c.rss_total for c in kv[1])):
        print("\n%s  (%s)" % (home_rel(proj), fmt_bytes(sum(c.rss_total for c in items))))
        for c in items:
            ports = " :%s" % ",".join(map(str, c.proc.ports)) if c.proc.ports else ""
            extra = " +%d child" % len(c.children) if c.children else ""
            flag = "  [%s]" % c.skip if c.skip else ""
            print("  %-7d %-6s %-9s%s%s  %s%s" % (c.proc.pid, fmt_age(c.proc.age), fmt_bytes(c.rss_total),
                                                 ports, extra, short(c.proc.cmd), flag))
            if verbose:
                print("          why (%.1f): %s" % (c.score, ", ".join(c.reasons)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="stray", description="Find and kill dead processes your dev tools and AI agents left behind.")
    ap.add_argument("command", nargs="?", default="scan", choices=["scan", "kill"],
                    help="scan (default, read-only) or kill")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--all", action="store_true", help="also list low-confidence matches (never killed)")
    ap.add_argument("--why", action="store_true", help="show the reasons behind each match")
    ap.add_argument("--min-age", type=int, default=300, metavar="SEC", help="ignore processes younger than this (default 300)")
    ap.add_argument("-y", "--yes", action="store_true", help="kill without asking")
    ap.add_argument("--pick", action="store_true", help="confirm each process one by one")
    ap.add_argument("--project", metavar="DIR", help="only processes of the project containing DIR")
    ap.add_argument("--version", action="version", version="stray " + __version__)
    a = ap.parse_args(argv)

    try:
        cands = scan(P.list_procs(), min_age=a.min_age, include_low=a.all)
    except Exception as e:  # enumeration failure must never look like "clean"
        print("stray: could not list processes: %s" % e, file=sys.stderr)
        return 2
    if a.project:
        want = os.path.abspath(a.project)
        cands = [c for c in cands if c.project == want or c.project.startswith(want + os.sep)]

    if a.json:
        print(json.dumps([{
            "pid": c.proc.pid, "project": c.project, "age_s": c.proc.age, "rss_bytes": c.rss_total,
            "children": [x.pid for x in c.children], "ports": c.proc.ports, "score": c.score,
            "reasons": c.reasons, "kill_eligible": not c.skip, "skip_reason": c.skip,
            "command": c.proc.cmd} for c in cands], indent=2))
        if a.command == "scan":
            return 0
    elif a.command == "scan":
        print_report(cands, a.why)
        if any(not c.skip for c in cands):
            print("\nRun `stray kill` to stop them (asks first). `stray kill --pick` to choose.")
        return 0
    else:
        print_report(cands, a.why)

    todo = [c for c in cands if not c.skip]
    if not todo:
        return 0
    if a.pick:
        chosen = []
        for c in todo:
            ans = input("Kill %d (%s, %s)? [Y/n] " % (c.proc.pid, short(c.proc.cmd, 40), fmt_bytes(c.rss_total))).strip().lower()
            if ans in ("", "y", "yes"):
                chosen.append(c)
        todo = chosen
    elif not a.yes:
        if not sys.stdin.isatty():
            print("stray: not a terminal; pass --yes to kill without asking.", file=sys.stderr)
            return 1
        if input("\nKill %d process group%s (%s)? [y/N] " % (len(todo), "" if len(todo) == 1 else "s",
                 fmt_bytes(sum(c.rss_total for c in todo)))).strip().lower() not in ("y", "yes"):
            print("Nothing killed.")
            return 0
    freed, bad = 0, 0
    for c in todo:
        ok, msg = kill_candidate(c)
        print("  %s %d: %s" % ("ok " if ok else "FAIL", c.proc.pid, msg))
        if ok:
            freed += c.rss_total
        else:
            bad += 1
    print("stray: freed about %s%s" % (fmt_bytes(freed), "" if not bad else ", %d failed" % bad))
    return 1 if bad else 0
