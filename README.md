# stray

Find and stop the dead processes your dev tools, closed terminals and AI coding agents left behind. Results are grouped by project and sized in RAM.

![demo](docs/demo.gif)

*The demo is real output from stray 0.1.0 on Linux. The three "projects" are fake dev servers spawned for the recording, and the typing is animated.*

```
$ pip install git+https://github.com/ahmedeidmansy/stray.git
$ stray scan          # read-only
$ stray kill          # asks before killing anything
```

The PyPI name `stray` belongs to another project. A `stray-procs` package is planned but is **not published yet**, so install from GitHub for now.

## Status: CI-tested on Linux, macOS and Windows

[![CI](https://github.com/ahmedeidmansy/stray/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedeidmansy/stray/actions/workflows/ci.yml)

Every push runs the tests and a real scan-and-kill smoke test on GitHub Actions runners (Python 3.9 and 3.12).

| Platform | What CI proves | Not proven |
|---|---|---|
| Linux (Ubuntu 24.04) | Process listing, orphan detection, grouping by project, `kill`, and the safety checks, with real spawned orphans. Also run by hand against real Node servers. | |
| macOS (GitHub runner) | Same real-orphan tests and smoke test pass: `ps` parsing, orphan detection, project grouping, `kill`. | Listening ports (`lsof`) and a real Node dev server. Not run on a personal Mac. |
| Windows (GitHub runner) | Same real-orphan tests and smoke test pass: PowerShell process listing, orphan detection, grouping, `taskkill`. One Windows bug found by CI (the `vite` pattern missed backslash paths) is fixed. | Listening ports (`netstat`), killing a deep process tree, a real Node dev server. Not run on a personal PC. |

A CI runner is a clean virtual machine, not a real developer's machine. Reports from real Macs and PCs are still welcome ([#1](https://github.com/ahmedeidmansy/stray/issues/1), [#2](https://github.com/ahmedeidmansy/stray/issues/2)). Python 3.9+ is tested; 3.8 is not.

## What it does

A process is flagged only when **both** are true:

1. It is an orphan: its parent exited, so it was adopted by init or the session manager.
2. It looks like dev or agent tooling: vite, next, webpack, jest, vitest, nodemon, pytest, uvicorn, cargo/go runners, headless Chrome or Playwright, MCP servers, AI agent processes.

Then it is scored (orphaned, no terminal, runs from `node_modules`, inside a project directory, older than 4h or 24h). Only matches at or above the threshold are listed. Processes younger than 5 minutes are ignored by default (`--min-age`).

```
stray scan            list stale processes, grouped by project (read-only)
stray scan --why      show the reasons behind each match
stray scan --json     machine-readable output
stray scan --all      also show low-confidence matches (never killed)
stray kill            ask, then stop them
stray kill --pick     confirm one by one
stray kill --yes      no prompt (needed when there is no terminal)
--project DIR         only the project containing DIR
```

## Safety model

- `scan` never kills anything. `kill` asks first, and with no terminal and no `--yes` it refuses.
- SIGTERM first, 5 seconds, then SIGKILL. On Windows: `taskkill /T`, then `/F`.
- The process start time is re-checked right before every kill, so a recycled PID is not hit.
- It never touches its own ancestors, other users' processes, system paths, or a protected list: databases, Docker, tmux/screen, editors and IDE helpers, ssh/gpg agents, systemd/launchd, ollama.
- Child processes are stopped together with their orphaned parent.
- If listing processes fails, it exits with an error instead of reporting "clean".

It is heuristic. A dev server you started on purpose and detached (`nohup npm run dev &`) looks like an orphan. Run `scan` and read the list before you `kill`.

## How it compares to existing tools

This is a crowded space and `stray` is not the first. Check these first, some may suit you better:

| Tool | Notes |
|---|---|
| [zclean](https://github.com/TheStack-ai/zclean) | The closest. Focused on AI coding runtimes and MCP, plus workspace caches, hourly audit, cleanup history, `protect` list. More featureful and more mature than stray. Needs Node. |
| [proc-cli](https://github.com/yazeed/proc-cli) | A general process manager (ports, PIDs, names). `proc orphans` finds leftovers, not on Windows. Rust, prebuilt binaries. |
| [reap](https://github.com/vignesh07/reap) | Weighted scoring for stale dev processes, Rust. stray's scoring idea is similar. |
| [fkill-cli](https://github.com/sindresorhus/fkill-cli) | Interactive manual killer. Does not decide what is stale. |
| mcp-reap, cc-reaper, proclean, mcp-janitor, DevWatchdog (macOS menu bar), dev-clean | Narrower or single-platform variants of the same idea. |

What stray adds, honestly, is small: it combines the scoring, the agent/MCP detection, the PID re-check and the JSON output in one tool with no install beyond Python, and it groups results by project with RAM totals so you can see where the memory went. If you only run Claude Code or Codex, zclean may fit better.

## Development

```
pip install -e . pytest
pytest
```

The tests spawn real orphaned processes on all three platforms (`tests/test_portable.py`, plus Unix-only extras in `tests/test_real.py`) and check that scan finds them, grouping, kill, and that live children, young processes and unrelated orphans are left alone.

## License

MIT, Ahmed Mansy.
