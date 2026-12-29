#!/usr/bin/python3 -I
"""Installs session-keeper for real, checks that it brings the real Claude Code back, and removes it again.

This changes the account it runs in, so it only runs on a throwaway machine such as GitHub Actions.
"""
import json, os, signal, subprocess, sys, time, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import fake_api

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("This test installs and uninstalls session-keeper in your account. It only runs on GitHub Actions.")

WIN, MAC, HOME = os.name == "nt", sys.platform == "darwin", Path.home()
BIN, SETTINGS = HOME / ".local/bin", HOME / ".claude/settings.json"
KEEPER = [str(BIN / "session-keeper.cmd")] if WIN else [str(BIN / "session-keeper")]
WORK = HOME / "work"


def run(*cmd, check=True, **kw):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=120, **kw)
    if check and r.returncode:
        sys.exit(f"FAIL {' '.join(cmd)}\n{r.stdout}")
    return r.stdout


def install(*args):
    if WIN:
        args = ["-" + a.strip("-").replace("dry-run", "DryRun") for a in args]
        out = run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "install.ps1"), *args)
    else:
        out = run(str(ROOT / "install.sh"), *args)
    print("\n".join("    " + x for x in out.splitlines()), flush=True)
    return out


def ok(what, cond, more=""):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        print(more)
        for f in [HOME / "Library/Logs/session-keeper.log", HOME / ".local/state/session-keeper/keeper.log"]:
            if f.exists():
                print(f"--- {f}\n{f.read_text(errors='replace')}")
        if not (WIN or MAC):
            print(run("journalctl", "--user", "-u", "session-keeper", "--no-pager", "-n", "40", check=False))
        if not WIN:
            for p in run("tmux", "list-panes", "-a", "-F", "#{pane_id}", check=False).split():
                print(f"--- screen of {p}\n" + run("tmux", "capture-pane", "-p", "-t", p, check=False))
        sys.exit(1)


def wait(cond, secs):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(1)
    return False


def entry(sid):
    """What the keeper knows about a running session."""
    if f" {sid} " not in "".join(ln for ln in run(*KEEPER, "status").splitlines(True) if ln.startswith("running")):
        return None
    for f in (HOME / ".local/state/session-keeper").glob("*-*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d["sid"] == sid and "dead" not in d:
            return d


def type_in(sid, text):
    if WIN:
        run(*KEEPER, "console", str(entry(sid)["pid"]), text, "always")
    else:
        run("tmux", "send-keys", "-t", entry(sid)["pane"], "-l", text)
        time.sleep(1)
        run("tmux", "send-keys", "-t", entry(sid)["pane"], "Enter")


WORK.mkdir(exist_ok=True)
api = fake_api.start(HOME, [WORK])
d = json.loads(SETTINGS.read_text())
d["hooks"] = {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}
SETTINGS.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
before = json.loads(SETTINGS.read_text(encoding="utf-8"))

install("--dry-run")
ok("a dry run changes nothing", json.loads(SETTINGS.read_text(encoding="utf-8")) == before and not (BIN / Path(KEEPER[0]).name).exists())
install()
after = json.loads(SETTINGS.read_text(encoding="utf-8"))
ok("hooks were added and the user's own hook is still there", len(after["hooks"]) == 3 and "echo mine" in json.dumps(after))
ok("installing again changes no settings", "nothing to change" in install())

sid = str(uuid.uuid4())
if WIN:
    subprocess.run(f'cmd /c start "claude" cmd /k claude --session-id {sid}', cwd=WORK)
else:
    run("tmux", "new-session", "-d", "-s", "test", "-c", str(WORK), "-x", "120", "-y", "30")
    run("tmux", "send-keys", "-t", "test", f"claude --session-id {sid}", "Enter")
ok("the installed hooks report a real Claude session", wait(lambda: entry(sid), 60))
time.sleep(5)
type_in(sid, "please STALL")
ok("Claude is at work", wait(lambda: any(u and "STALL" in u[-1] for u in api.seen), 30))
time.sleep(5)
os.kill(entry(sid)["pid"], signal.SIGTERM if WIN else signal.SIGKILL)
ok("the installed watcher reopened it and it continued",
   wait(lambda: any(u and "Automatic message from session-keeper" in u[-1] for u in api.seen), 90))
print("    " + run(*KEEPER, "status").strip())

run(*KEEPER, "restart")
ok("restart works, and the session is still watched", wait(lambda: entry(sid), 10))
if WIN:
    print((HOME / ".local/state/session-keeper/keeper.log").read_text(encoding="utf-8"))
install("--uninstall")
ok("uninstalling brings back the old settings", json.loads(SETTINGS.read_text(encoding="utf-8")) == before, SETTINGS.read_text())
ok("the program is gone", not (BIN / Path(KEEPER[0]).name).exists())
watchers = run("powershell", "-NoProfile", "-c", "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*session-keeper*run*' -and $_.Name -like 'python*' } | ForEach-Object CommandLine") if WIN \
    else run("pgrep", "-fl", "session-keeper run", check=False)
ok("the watcher is stopped", not watchers.strip(), watchers)
