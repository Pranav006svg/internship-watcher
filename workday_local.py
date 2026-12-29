"""Check every Workday board from a home internet connection and push the results.

Workday rate-limits GitHub's servers, so this runs on a home computer (see setup_laptop.ps1). It writes only
state/workday_local.json, which the GitHub run never writes, so the two cannot conflict. Standard library only.
Usage: python workday_local.py [--no-push]
"""
import json, os, subprocess, sys
from datetime import datetime

import watcher as w

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join("state", "workday_local.json")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # no console flashing up on Windows
w.WORKDAY_GAP = float(os.environ.get("WORKDAY_GAP", "2"))
MAX_SECONDS = 15 * 60


def log(msg):
    line = f"{datetime.now(w.IST):%Y-%m-%d %H:%M IST} {msg}"
    if sys.stdout: print(line)
    path = os.path.join(HERE, "workday_local.log")
    if os.path.exists(path) and os.path.getsize(path) > 500_000: os.replace(path, path + ".old")
    with open(path, "a", encoding="utf-8") as f: f.write(line + "\n")


def git(*args):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if not (sys.stdin and sys.stdin.isatty()): env["GCM_INTERACTIVE"] = "never"     # scheduled run: fail, don't wait for a sign-in
    r = subprocess.run(["git", "-C", HERE, *args], capture_output=True, text=True, env=env, creationflags=NO_WINDOW, timeout=300)
    if r.returncode: raise RuntimeError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def load(path, default):
    path = os.path.join(HERE, path)
    if not os.path.exists(path): return default
    with open(path, encoding="utf-8") as f: return json.load(f)


def main():
    push = "--no-push" not in sys.argv
    if push: git("pull", "-q", "--rebase", "--autostash")
    boards = load("sources.json", {})["workday"]
    old = load(OUT, {})
    w.WORKDAY_FACETS.update(load(os.path.join("state", "workday.json"), {}).get("facets") or {})
    w.WORKDAY_FACETS.update(old.get("facets") or {})
    results, cursor = w.run_workday(boards, old.get("cursor", 0), seconds=MAX_SECONDS)
    now = datetime.now(w.IST).strftime("%Y-%m-%d %H:%M IST")

    saved = {c: b for c, b in (old.get("boards") or {}).items() if c in boards}     # a failed board keeps its last good result
    failed = []
    for name, rows, err, _ in results:
        company = name.split(":", 1)[1]
        if err: failed.append(f"{company} ({err})")
        else: saved[company] = {"checked": now, "found": len(rows), "postings": [p for p in rows if w.keep(p)]}
    good = len(results) - len(failed)
    log(f"{good}/{len(boards)} Workday boards read, {sum(len(b['postings']) for b in saved.values())} India intern roles"
        + (f"; failed: {', '.join(failed)}" if failed else "") + (f"; stopped early: {w.WORKDAY_STATE['stopped']}" if w.WORKDAY_STATE["stopped"] else ""))
    if not good: return 1

    with open(os.path.join(HERE, OUT), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"checked": now, "cursor": cursor, "facets": w.WORKDAY_FACETS, "boards": saved}, f, indent=1, sort_keys=True, ensure_ascii=False)
    if not push: return 0
    git("add", OUT.replace(os.sep, "/"))
    git("-c", "user.name=internship-watcher", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-q", "-m", "Update Workday results from home computer", "--", OUT.replace(os.sep, "/"))
    for attempt in range(3):
        git("pull", "-q", "--rebase", "--autostash")
        try:
            git("push", "-q"); break
        except RuntimeError:
            if attempt == 2: raise
    log("pushed")
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        log(f"FAILED: {type(e).__name__}: {e}")
        sys.exit(1)
