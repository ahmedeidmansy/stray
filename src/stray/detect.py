"""Decide which processes are stray: orphaned, and clearly dev/agent leftovers."""
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from . import procs as P

# (regex on command line, kind, label, points)
PATTERNS = [
    (r"\bnext[ -](dev|start|server)\b|next-server", "dev", "next dev", 5),
    (r"(^|[/\\\s])vite(\s|$)|vitest|\bwebpack(-dev-server)?\s+(serve|--watch)|webpack-dev-server", "dev", "vite/webpack/vitest", 5),
    (r"\bjest\b|\bmocha\b|\bplaywright\b.*(test|run-server)|\bcypress\b", "test", "test runner", 5),
    (r"\b(nodemon|tsx\s+watch|ts-node-dev|tsc\s+(-w|--watch)|storybook|astro\s+dev|nuxt\s+dev|remix\s+dev|expo\s+start|parcel|turbo\s+(run\s+)?dev|esbuild\s+--service|concurrently)\b", "dev", "watcher/dev server", 5),
    (r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?(dev|test|start|serve|watch)\b|npm exec|npx\b", "dev", "package script", 4),
    (r"\bcargo\s+(watch|test|run)\b|\bgo\s+(test|run)\b|\bair\b", "dev", "cargo/go", 4),
    (r"\b(pytest|uvicorn|gunicorn|flask\s+run|manage\.py\s+runserver|hypercorn|streamlit\s+run|jupyter(-lab|-notebook)?)\b", "dev", "python dev", 5),
    (r"\b(rails\s+s(erver)?|puma|bundle\s+exec\s+(rails|rspec))\b", "dev", "ruby dev", 5),
    (r"chrome-headless-shell|HeadlessChrome|--headless|puppeteer|playwright[/\\]|ms-playwright|chromium.*--remote-debugging", "browser", "headless browser", 5),
    (r"\bmcp\b|modelcontextprotocol|mcp-server|server-(filesystem|memory|github|puppeteer)", "agent", "MCP server", 5),
    (r"\b(claude|codex|gemini|aider|cursor-agent|opencode)\b", "agent", "AI agent", 4),
]
PATTERNS = [(re.compile(rx, re.I), k, l, w) for rx, k, l, w in PATTERNS]

# Never touch these, whatever their score.
PROTECT = re.compile(
    r"(^|[/\s\\])(postgres|postmaster|mysqld|mariadbd|mongod|redis-server|redis|memcached|dockerd|containerd|"
    r"docker|supervisord|pm2|forever|systemd|launchd|sshd|ssh-agent|gpg-agent|tmux|screen|"
    r"vim|nvim|emacs|code|code-server|Code Helper|cursor|windsurf|idea|webstorm|pycharm|"
    r"Xorg|gnome-shell|explorer|svchost|ollama)(\.exe)?(\s|$|:)", re.I)
PROTECT_PATH = ("/Applications/", "/System/", "/usr/bin/", "/usr/sbin/", "/usr/lib/systemd/",
                "/sbin/", "C:\\Windows\\")
MARKERS = ("package.json", "pyproject.toml", "Cargo.toml", "go.mod", "Gemfile", "pom.xml", ".git")


@dataclass
class Candidate:
    proc: P.Proc
    score: float
    kind: str
    reasons: List[str]
    project: str
    children: List[P.Proc] = field(default_factory=list)
    skip: Optional[str] = None      # why it is not kill-eligible

    @property
    def rss_total(self) -> int:
        return self.proc.rss + sum(c.rss for c in self.children)


def project_root(p: P.Proc) -> str:
    start = p.cwd
    m = re.search(r"((?:/|[A-Za-z]:\\)\S*?)[/\\]node_modules[/\\]", p.cmd)
    if m and os.path.isabs(m.group(1)):
        start = m.group(1)
    if not start or start in ("/", ""):
        return "(no project)"
    cur = start
    while True:
        try:
            if any(os.path.exists(os.path.join(cur, mk)) for mk in MARKERS):
                return cur
        except OSError:
            pass
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    return "(no project)"


def ancestors(by_pid: Dict[int, P.Proc], pid: int) -> Set[int]:
    seen, cur = set(), pid
    while cur in by_pid and cur not in seen:
        seen.add(cur)
        cur = by_pid[cur].ppid
    seen.add(cur)
    return seen


def descendants(kids: Dict[int, List[P.Proc]], pid: int) -> List[P.Proc]:
    out, stack = [], list(kids.get(pid, []))
    while stack:
        c = stack.pop()
        out.append(c)
        stack.extend(kids.get(c.pid, []))
    return out


def _win_created(p: P.Proc) -> int:
    m = re.search(r"Date\((\d+)\)", p.start or "")
    return int(m.group(1)) if m else 0


def is_orphan(p: P.Proc, by_pid: Dict[int, P.Proc]) -> Optional[str]:
    if p.ppid == 1 or p.ppid == 0:
        return "orphaned (parent exited)"
    par = by_pid.get(p.ppid)
    if par is None:
        return "orphaned (parent gone)"
    if P.IS_WIN and _win_created(par) > _win_created(p) > 0:
        return "orphaned (parent PID was reused)"   # Windows recycles PIDs; a parent younger than its child is a different process
    if not P.IS_WIN and re.match(r"(systemd|launchd)\b", par.name) and not p.has_tty:
        return "orphaned (adopted by session manager)"
    return None


def scan(procs: List[P.Proc], min_age: int = 300, me: Optional[int] = None,
         include_low: bool = False, threshold: float = 6.0) -> List[Candidate]:
    me = me or os.getpid()
    by_pid = {p.pid: p for p in procs}
    kids: Dict[int, List[P.Proc]] = {}
    for p in procs:
        kids.setdefault(p.ppid, []).append(p)
    mine = ancestors(by_pid, me)
    uid = os.getuid() if hasattr(os, "getuid") else -1

    raw: List[Candidate] = []
    for p in procs:
        if p.pid in mine or p.pid == me:
            continue
        if uid != -1 and p.uid != uid:
            continue
        if p.age < min_age:
            continue
        orphan = is_orphan(p, by_pid)
        if not orphan:
            continue
        hit = None
        for rx, kind, label, w in PATTERNS:
            if rx.search(p.cmd):
                hit = (kind, label, w)
                break
        if not hit:
            continue
        kind, label, w = hit
        score, reasons = float(w), [label]
        if re.search(r"[/\\]node_modules[/\\]", p.cmd):
            score += 2; reasons.append("runs from node_modules")
        score += 3; reasons.append(orphan)
        if not p.has_tty and not P.IS_WIN:
            score += 1.5; reasons.append("no terminal")
        if p.age > 86400:
            score += 3; reasons.append("older than 24h")
        elif p.age > 4 * 3600:
            score += 2; reasons.append("older than 4h")
        c = Candidate(p, score, kind, reasons, "")
        if PROTECT.search(p.cmd.split(" ")[0]) or any(p.cmd.startswith(x) for x in PROTECT_PATH):
            c.skip = "protected process"
        raw.append(c)

    P.fill_cwd([c.proc for c in raw])
    cand_pids = {c.proc.pid for c in raw}
    out = []
    for c in raw:
        if c.proc.ppid in cand_pids:        # shown under its parent instead
            continue
        c.project = project_root(c.proc)
        if c.project != "(no project)":
            c.score += 2; c.reasons.append("inside a project dir")
        c.children = descendants(kids, c.proc.pid)
        if c.score < threshold and not include_low:
            continue
        if c.score < threshold:
            c.skip = c.skip or "low confidence"
        out.append(c)
    P.fill_ports([c.proc for c in out])
    out.sort(key=lambda c: -c.rss_total)
    return out
