"""Smoke test of the installed CLI: spawn a real orphan, `stray scan --json` must find it, `stray kill --yes` must stop it."""
import json, os, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_portable as t

tmp = tempfile.mkdtemp()
proj, server = t.make_project(tmp)
t.spawn_orphan(proj, server)
try:
    r = subprocess.run(["stray", "scan", "--min-age", "0", "--json"], capture_output=True, text=True)
    print(r.stdout, r.stderr)
    if not (r.returncode == 0 and t.mine(json.loads(r.stdout), proj)):
        sys.path.insert(0, os.path.join(t.ROOT, "src"))
        from stray import procs
        print("DEBUG proj", proj)
        for p in procs.list_procs():
            if "vite" in p.cmd or p.pid == os.getpid():
                print("DEBUG", p)
        from stray import detect
        allp = procs.list_procs()
        by = {p.pid: p for p in allp}
        v = [p for p in allp if "vite" in p.cmd][0]
        print("DEBUG orphan?", detect.is_orphan(v, by), "in my ancestors?", v.pid in detect.ancestors(by, os.getpid()),
              "protect?", bool(detect.PROTECT.search(v.cmd.split(" ")[0])))
        print("DEBUG scan()", detect.scan(allp, min_age=0, include_low=True))
        print(subprocess.run(["stray", "scan", "--all", "--why", "--min-age", "0"], capture_output=True, text=True).stdout)
        raise AssertionError("scan did not find the orphan")
    r = subprocess.run(["stray", "kill", "--min-age", "0", "--yes", "--project", proj], capture_output=True, text=True)
    print(r.stdout, r.stderr)
    assert r.returncode == 0, "kill failed"
    for _ in range(30):
        if not t.server_pids(server):
            break
        time.sleep(0.3)
    assert not t.server_pids(server), "orphan still running after kill"
    print("SMOKE OK")
finally:
    t.force_kill(server)
