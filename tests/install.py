#!/usr/bin/python3 -I
"""Installs session-healer for real, checks that it brings the real Claude Code back, and removes it again.

This changes the account it runs in, so it only runs on a throwaway machine such as GitHub Actions.
"""
import json, os, re, signal, subprocess, sys, time, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import fake_api

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("This test installs and uninstalls session-healer in your account. It only runs on GitHub Actions.")

WIN, MAC, HOME = os.name == "nt", sys.platform == "darwin", Path.home()
BIN, SETTINGS = HOME / ".local/bin", HOME / ".claude/settings.json"
HEALER = [str(BIN / "session-healer.cmd")] if WIN else [str(BIN / "session-healer")]
WORK = HOME / "work"


def run(*cmd, check=True, **kw):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=120, **kw)
    if check and r.returncode:
        sys.exit(f"FAIL {' '.join(cmd)}\n{r.stdout}")
    return r.stdout


def install(*args, root=ROOT):
    if WIN:
        args = ["-" + a.strip("-").replace("dry-run", "DryRun") for a in args]
        out = run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "install.ps1"), *args)
    else:
        out = run(str(root / "install.sh"), *args)
    print("\n".join("    " + x for x in out.splitlines()), flush=True)
    return out


def ok(what, cond, more=""):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        print(more)
        for f in [HOME / "Library/Logs/session-healer.log", HOME / ".local/state/session-healer/healer.log"]:
            if f.exists():
                print(f"--- {f}\n{f.read_text(errors='replace')}")
        if not (WIN or MAC):
            print(run("journalctl", "--user", "-u", "session-healer", "--no-pager", "-n", "40", check=False))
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


def watchers():
    """Command lines of the watchers that run now."""
    if WIN:
        out = run("powershell", "-NoProfile", "-c", "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'session-(healer|keeper).* run$' -and $_.Name -like 'python*' } | ForEach-Object CommandLine")
    else:
        out = run("ps", "-axo", "args=")
    return [x for x in out.splitlines() if re.search(r"session-(healer|keeper)\S*\s+run\s*$", x)]


def entry(sid):
    """What the healer knows about a running session."""
    if f" {sid} " not in "".join(ln for ln in run(*HEALER, "status").splitlines(True) if ln.startswith("running")):
        return None
    for f in (HOME / ".local/state/session-healer").glob("*-*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d["sid"] == sid and "dead" not in d:
            return d


def type_in(sid, text):
    if WIN:
        run(*HEALER, "console", str(entry(sid)["pid"]), text, "always")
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

# People who have it under its old name, session-keeper
old = HOME / "old-version"
run("git", "clone", "-q", "https://github.com/iamGNU/session-keeper.git", str(old))
run("git", "-C", str(old), "checkout", "-q", "2b4be05")
install(root=old)
(HOME / ".config/session-keeper").mkdir(parents=True, exist_ok=True)
(HOME / ".config/session-keeper/options").write_text("MEMORY=65\n")
install()
hooks = json.loads(SETTINGS.read_text(encoding="utf-8"))["hooks"]
ours = [json.dumps(h) for g in sum(hooks.values(), []) for h in g["hooks"] if "session-" in json.dumps(h)]
ok("the hooks were changed to the new name", len(ours) == 3 and all("session-healer" in h for h in ours), ours)
ok("only the new watcher runs", len(watchers()) == 1 and "session-healer" in watchers()[0], watchers())
ok("the options were taken over", (HOME / ".config/session-healer/options").read_text() == "MEMORY=65\n")
run(*([sys.executable, "-I", "-X", "utf8", str(BIN / "session-keeper.py")] if WIN else [str(BIN / "session-keeper")]), "status")
ok("the old command still works", True)
install("--uninstall")
(HOME / ".config/session-healer/options").unlink()
ok("uninstalling removes both names", not list(BIN.glob("session-*")) and json.loads(SETTINGS.read_text(encoding="utf-8")) == before, list(BIN.glob("session-*")))

install("--dry-run")
ok("a dry run changes nothing", json.loads(SETTINGS.read_text(encoding="utf-8")) == before and not (BIN / Path(HEALER[0]).name).exists())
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
   wait(lambda: any(u and "Automatic message from session-healer" in u[-1] for u in api.seen), 90))
print("    " + run(*HEALER, "status").strip())

run(*HEALER, "restart")
ok("restart works, and the session is still watched", wait(lambda: entry(sid), 10))
if WIN:
    print((HOME / ".local/state/session-healer/healer.log").read_text(encoding="utf-8"))
install("--uninstall")
ok("uninstalling brings back the old settings", json.loads(SETTINGS.read_text(encoding="utf-8")) == before, SETTINGS.read_text())
ok("the program is gone", not (BIN / Path(HEALER[0]).name).exists())
ok("the watcher is stopped", not watchers(), watchers())
