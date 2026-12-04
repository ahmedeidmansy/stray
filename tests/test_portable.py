"""Cross-platform real-process tests (Linux, macOS, Windows). Spawns genuine orphans using Python itself."""
import json, os, subprocess, sys, tempfile, textwrap, time
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLAGS = {}
if sys.platform.startswith("win"):
    FLAGS["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
else:
    FLAGS["start_new_session"] = True


def stray(*args):
    return subprocess.run([sys.executable, "-m", "stray"] + list(args), capture_output=True,
                          text=True, cwd=ROOT, timeout=120)


def make_project(root):
    proj = os.path.join(root, "demo-app")
    os.makedirs(os.path.join(proj, "node_modules", ".bin"))
    open(os.path.join(proj, "package.json"), "w").write("{}")
    server = os.path.join(proj, "node_modules", ".bin", "vite")   # python runs it; the command line ends in /vite
    open(server, "w").write("import time\ntime.sleep(600)\n")
    return os.path.realpath(proj), os.path.join(os.path.realpath(proj), "node_modules", ".bin", "vite")


def spawn_orphan(proj, server):
    """A launcher process starts the server, then exits, so the server's parent is gone."""
    launcher = textwrap.dedent("""
        import subprocess, sys
        subprocess.Popen([sys.executable, %r], cwd=%r, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **%r)
    """) % (server, proj, FLAGS)
    subprocess.run([sys.executable, "-c", launcher], check=True, timeout=60)
    deadline = time.time() + 15
    while time.time() < deadline:
        found = server_pids(server)
        if found:
            return found
        time.sleep(0.3)
    raise AssertionError("orphan did not start")


def server_pids(server):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from stray import procs
    return [p.pid for p in procs.list_procs() if server in p.cmd]


def force_kill(server):
    for pid in server_pids(server):
        try:
            if sys.platform.startswith("win"):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(pid, 9)
        except OSError:
            pass


@pytest.fixture
def orphan():
    # not pytest's tmp_path: its directory name contains "pytest", which would match stray's pytest pattern and hide bugs
    proj, server = make_project(tempfile.mkdtemp())
    pids = spawn_orphan(proj, server)
    yield proj, server, pids
    force_kill(server)


def mine(data, proj):
    return [d for d in data if os.path.normcase(os.path.realpath(d["project"])) == os.path.normcase(proj)]


def test_list_procs_sees_this_process():
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from stray import procs
    me = [p for p in procs.list_procs() if p.pid == os.getpid()]
    assert me and me[0].rss > 0 and "python" in me[0].cmd.lower() or "pytest" in me[0].cmd.lower()


def test_scan_finds_orphan_grouped_by_project(orphan):
    proj, server, pids = orphan
    r = stray("scan", "--min-age", "0", "--json")
    assert r.returncode == 0, r.stderr
    found = mine(json.loads(r.stdout), proj)
    assert found, r.stdout
    assert found[0]["kill_eligible"] and found[0]["rss_bytes"] > 0


def test_kill_stops_orphan(orphan):
    proj, server, pids = orphan
    r = stray("kill", "--min-age", "0", "--yes", "--project", proj)
    assert r.returncode == 0, r.stdout + r.stderr
    deadline = time.time() + 10
    while time.time() < deadline and server_pids(server):
        time.sleep(0.3)
    assert not server_pids(server), r.stdout


def test_young_process_ignored_by_default(orphan):
    proj, server, pids = orphan
    assert not mine(json.loads(stray("scan", "--json").stdout), proj)


def test_kill_without_terminal_and_without_yes_refuses(orphan):
    proj, server, pids = orphan
    r = subprocess.run([sys.executable, "-m", "stray", "kill", "--min-age", "0", "--project", proj],
                       capture_output=True, text=True, cwd=ROOT, stdin=subprocess.DEVNULL, timeout=120)
    assert r.returncode == 1 and server_pids(server)


def test_scan_alone_kills_nothing(orphan):
    proj, server, pids = orphan
    stray("scan", "--min-age", "0")
    assert server_pids(server)


def test_live_child_is_left_alone():
    proj, server = make_project(tempfile.mkdtemp())
    parent = subprocess.Popen([sys.executable, "-c",
        "import subprocess,sys,time; c=subprocess.Popen([sys.executable,%r]); time.sleep(600)" % server])
    try:
        deadline = time.time() + 15
        while time.time() < deadline and not server_pids(server):
            time.sleep(0.3)
        assert server_pids(server)
        assert not mine(json.loads(stray("scan", "--min-age", "0", "--json").stdout), proj)
    finally:
        force_kill(server)
        parent.kill()
