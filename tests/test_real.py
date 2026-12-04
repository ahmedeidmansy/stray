"""Real-process tests: spawn genuine orphans and check scan/kill. Unix only."""
import json, os, shutil, subprocess, sys, tempfile, textwrap, time
import pytest

pytestmark = pytest.mark.skipif(sys.platform.startswith("win"), reason="spawns unix orphans")
PY = [sys.executable, "-m", "stray"]


def make_project(root, name="demo-app"):
    proj = os.path.join(root, name)
    os.makedirs(os.path.join(proj, "node_modules", ".bin"))
    open(os.path.join(proj, "package.json"), "w").write("{}")
    vite = os.path.join(proj, "node_modules", ".bin", "vite")
    open(vite, "w").write("#!/bin/sh\nsleep 600 &\nwait\n")
    os.chmod(vite, 0o755)
    return proj, vite


def spawn_orphan(proj, vite, keep_tty_parent=False):
    # double fork: the intermediate shell exits, leaving vite adopted by init
    setsid = "setsid " if shutil.which("setsid") else ""   # macOS has no setsid binary
    subprocess.run(["sh", "-c", "cd '%s' && (%s'%s' </dev/null >/dev/null 2>&1 &)" % (proj, setsid, vite)], check=True)
    time.sleep(0.5)


def is_zombie(pid):
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return out == "" or out.startswith("Z")


def pids(cmd_part):
    out = subprocess.run(["pgrep", "-f", cmd_part], capture_output=True, text=True).stdout.split()
    return [int(x) for x in out]


@pytest.fixture
def proj(tmp_path):
    p, v = make_project(str(tmp_path))
    yield p, v
    for pid in pids(v):
        try: os.kill(pid, 9)
        except OSError: pass


def run(*args):
    return subprocess.run(PY + list(args), capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(__file__)))


def test_orphan_found_grouped_and_killed(proj):
    p, v = proj
    spawn_orphan(p, v)
    assert pids(v), "fixture did not start"
    r = run("scan", "--min-age", "0", "--json")
    data = json.loads(r.stdout)
    mine = [d for d in data if d["project"] == os.path.realpath(p) or d["project"] == p]
    assert mine, data
    assert mine[0]["kill_eligible"] and mine[0]["rss_bytes"] > 0
    r = run("kill", "--min-age", "0", "--yes", "--project", p)
    assert r.returncode == 0, r.stdout + r.stderr
    time.sleep(0.5)
    assert not [x for x in pids(v) if not is_zombie(x)]


def test_live_child_of_a_running_shell_is_left_alone(proj):
    p, v = proj
    # parent shell stays alive, so this is NOT an orphan
    parent = subprocess.Popen(["sh", "-c", "cd '%s' && '%s' & wait" % (p, v)])
    time.sleep(0.5)
    try:
        data = json.loads(run("scan", "--min-age", "0", "--json").stdout)
        assert not [d for d in data if d["project"] in (p, os.path.realpath(p))]
    finally:
        parent.kill(); [os.kill(x, 9) for x in pids(v)]


def test_young_process_ignored_by_default(proj):
    p, v = proj
    spawn_orphan(p, v)
    data = json.loads(run("scan", "--json").stdout)   # default min age 5 min
    assert not [d for d in data if d["project"] in (p, os.path.realpath(p))]


def test_unrelated_orphan_sleep_not_flagged(tmp_path):
    subprocess.run(["sh", "-c", "(sleep 77 </dev/null >/dev/null 2>&1 &)"], check=True)
    time.sleep(0.3)
    try:
        data = json.loads(run("scan", "--min-age", "0", "--all", "--json").stdout)
        assert not [d for d in data if "sleep 77" in d["command"]]
    finally:
        subprocess.run(["pkill", "-f", "sleep 77"])


def test_kill_without_tty_and_without_yes_refuses(proj):
    p, v = proj
    spawn_orphan(p, v)
    r = run("kill", "--min-age", "0", "--project", p)
    assert r.returncode == 1 and pids(v)


def test_dry_scan_kills_nothing(proj):
    p, v = proj
    spawn_orphan(p, v)
    run("scan", "--min-age", "0")
    assert pids(v)
