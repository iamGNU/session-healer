#!/usr/bin/python3 -I
"""Tests the keeper with a stand-in for Claude, on its own tmux server and in its own home folder.

Your real sessions, settings and tmux are not touched, and nothing is sent to Anthropic.
Needs tmux, python3 and systemd-run. Takes about half a minute; the cases run side by side.
"""
import json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEPER, CONTAIN = ROOT / "scripts/session-keeper", ROOT / "scripts/claude-contain"

# Behaves like Claude as far as the keeper can see: process name, hooks, transcript, status file, prompt.
FAKE = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
args, home = sys.argv[1:], Path.home()
sid = args[args.index("--resume") + 1] if "--resume" in args else os.environ["FAKE_SID"]
rest = args[args.index("--resume") + 2:] if "--resume" in args else []
prompt = rest[0] if rest and not rest[0].startswith("--") else ""
tr = home / f".claude/projects/p/{sid}.jsonl"
tr.parent.mkdir(parents=True, exist_ok=True)
def hook(ev, **kw):
    subprocess.run([os.environ["FAKE_KEEPER"], "hook"], text=True,
                   input=json.dumps(dict(hook_event_name=ev, session_id=sid, transcript_path=str(tr), **kw)))
def log(d):
    with open(tr, "a") as f: f.write(json.dumps(d) + "\n")
def status(s):
    p = home / f".claude/sessions/{os.getpid()}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dict(pid=os.getpid(), sessionId=sid, status=s, statusUpdatedAt=int(time.time() * 1000))))
def got(kind, text):
    with open(home / "got.log", "a") as f: f.write(json.dumps([sid, kind, text]) + "\n")
def turn(text):
    log(dict(type="user", message=dict(content=text)))
    if text == "work": status("busy"); return
    if text == "neterr": log(dict(type="assistant", isApiErrorMessage=True, error="server_error", message={}))
    else: log(dict(type="assistant", message=dict(stop_reason="end_turn")))
    status("idle")
got("start", prompt)
hook("SessionStart")
status("idle")
if prompt: turn(prompt)
while True:
    print("\u276f ", end="", flush=True)
    ln = sys.stdin.readline()
    if not ln: break
    ln = ln.strip()
    if ln == "/exit": hook("SessionEnd", reason="prompt_input_exit"); break
    if ln: got("typed", ln); turn(ln)
'''


class Rig:
    """One isolated home folder, tmux server and keeper."""

    def __init__(self, name, online=True, **env):
        self.home = Path(tempfile.mkdtemp(prefix=f"keeper-test-{name}-"))
        self.sock, self.log = f"keeper-test-{name}-{os.getpid()}", self.home / "keeper.log"
        self.net = socket.socket()
        self.net.bind(("127.0.0.1", 0))
        if online:
            self.net.listen(50)
        (self.home / "fake.py").write_text(FAKE)
        (self.home / "work").mkdir()
        (self.home / ".bashrc").write_text("PS1='$ '\n")
        claude = self.home / "claude"
        claude.write_text(f'#!/bin/bash\nexec -a claude /usr/bin/python3 -I {self.home}/fake.py "$@"\n')
        claude.chmod(0o755)
        keep = {k: os.environ[k] for k in ("PATH", "LANG", "XDG_RUNTIME_DIR", "USER") if k in os.environ}
        self.env = dict(keep, HOME=str(self.home), SHELL="/bin/bash", TERM="xterm-256color", LANG="C.UTF-8",
                        FAKE_KEEPER=str(KEEPER), SESSION_KEEPER_TMUX=f"-L {self.sock} -f /dev/null",
                        SESSION_KEEPER_STATE=str(self.home / "state"), SESSION_KEEPER_CLAUDE=str(claude),
                        SESSION_KEEPER_API=f"127.0.0.1:{self.net.getsockname()[1]}", SESSION_KEEPER_TICK="0.4",
                        SESSION_KEEPER_GRACE="1.5", SESSION_KEEPER_SETTLE="2",
                        DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent", **env)
        self.server()
        self.keeper = subprocess.Popen([str(KEEPER), "run"], env=self.env, stdout=open(self.log, "w"), stderr=subprocess.STDOUT)

    def tmux(self, *a):
        r = subprocess.run(["tmux", "-L", self.sock, "-f", "/dev/null", *a], env=self.env, capture_output=True, text=True)
        return r.stdout.strip()

    def server(self):
        self.tmux("new-session", "-d", "-s", "base", "-c", str(self.home / "work"))

    def open(self, sid="s1"):
        pane = self.tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "base:", "-c", str(self.home / "work"))
        time.sleep(0.5)
        self.type(pane, f"FAKE_SID={sid} {self.home}/claude --model test")
        self.wait(lambda: self.pid(sid), "stand-in started")
        time.sleep(1)
        return pane

    def type(self, pane, text, enter=True):
        self.tmux("send-keys", "-t", pane, "-l", text)
        if enter:
            self.tmux("send-keys", "-t", pane, "Enter")

    def send(self, pane, text):
        """Type a message and wait until the stand-in has dealt with it."""
        self.type(pane, text)
        self.wait(lambda: text in self.got("typed"), f"stand-in read {text!r}")
        time.sleep(0.8)

    def got(self, kind=None):
        try:
            rows = [json.loads(x) for x in (self.home / "got.log").read_text().splitlines()]
        except OSError:
            rows = []
        return [r[2] for r in rows if kind in (None, r[1])]

    def pid(self, sid="s1"):
        for p in (self.home / "state").glob("*-*.json"):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if d["sid"] == sid and os.path.exists(f"/proc/{d['pid']}"):
                return d["pid"]
        return None

    def kill(self):
        old = self.pid()
        os.kill(old, signal.SIGKILL)
        return old

    def wait(self, cond, what, secs=20):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return
            time.sleep(0.2)
        raise AssertionError(f"timed out: {what}\nkeeper said:\n{self.log.read_text()}\nscreen got: {self.got()}")

    def stays(self, cond, what, secs=6):
        end = time.time() + secs
        while time.time() < end:
            assert cond(), f"{what}\nkeeper said:\n{self.log.read_text()}\nscreen got: {self.got()}"
            time.sleep(0.2)

    def close(self):
        self.keeper.kill()
        self.keeper.wait()
        self.tmux("kill-server")
        self.net.close()
        shutil.rmtree(self.home, ignore_errors=True)


def case_killed_while_idle_reopens_and_waits(r):
    p = r.open()
    r.send(p, "hello")
    r.kill()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    r.stays(lambda: r.got("start") == ["", ""] and r.got("typed") == ["hello"], "must not be told to continue", 3)


def case_killed_before_first_message_is_forgotten(r):
    r.open()
    r.kill()
    r.stays(lambda: len(r.got("start")) == 1, "there is no conversation to reopen")


def case_killed_while_working_reopens_and_continues(r):
    p = r.open()
    r.send(p, "work")
    r.kill()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    assert r.got("start")[1].startswith("[Automatic message from session-keeper"), r.got()
    pid = r.pid() or time.sleep(1) or r.pid()
    assert "--model\0test" in Path(f"/proc/{pid}/cmdline").read_text(), "start options were lost"


def case_exit_stays_closed(r):
    p = r.open()
    r.send(p, "hello")
    r.type(p, "/exit")
    r.stays(lambda: len(r.got("start")) == 1, "a session closed with /exit was reopened")


def case_closed_pane_stays_closed(r):
    p = r.open()
    r.send(p, "hello")
    r.tmux("kill-pane", "-t", p)
    r.stays(lambda: len(r.got("start")) == 1, "a session whose pane was closed was reopened")


def case_tmux_server_killed_comes_back(r):
    r.send(r.open(), "hello")
    r.tmux("kill-server")
    time.sleep(1)
    r.server()
    r.wait(lambda: len(r.got("start")) == 2, "reopened in the new tmux server")


def case_connection_error_continues_when_online(r):
    p = r.open()
    r.type(p, "neterr")
    r.wait(lambda: r.got("typed"), "stand-in read it")
    r.stays(lambda: r.got("typed") == ["neterr"], "sent a message while offline", 5)
    r.net.listen(50)
    r.wait(lambda: len(r.got("typed")) == 2, "continued after the network came back")
    assert "connection error" in r.got("typed")[1]


def case_unsent_text_is_left_alone(r):
    p = r.open()
    r.type(p, "neterr")
    r.type(p, "my draft", enter=False)
    r.wait(lambda: r.got("typed"), "stand-in read it")
    r.stays(lambda: r.got("typed") == ["neterr"], "typed over the user's draft")
    assert "left alone" in r.log.read_text(), r.log.read_text()


def case_continue_can_be_turned_off(r):
    p = r.open()
    r.send(p, "work")
    r.kill()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    assert r.got("start")[1] == "", r.got()


def contain(cmd, home):
    env = dict(os.environ, HOME=str(home))
    # start from outside the slice, also when these tests are run by a contained Claude
    r = subprocess.run(["systemd-run", "--user", "--pipe", "--wait", "--quiet", "--collect", "--expand-environment=no",
                        f"--setenv=HOME={env['HOME']}", "--", str(CONTAIN), cmd], capture_output=True, text=True)
    return r.returncode, r.stdout


def case_wrapper(_):
    with tempfile.TemporaryDirectory(prefix="keeper-test-") as h:
        h = Path(h)
        inside = lambda c: "claude-work.slice" in contain(c, h)[1]
        assert inside("cat /proc/self/cgroup"), "a normal command was not contained"
        assert inside(": session-keeper; cat /proc/self/cgroup"), "mentioning the keeper skipped the limit"
        assert inside(f"{KEEPER} --help 2>/dev/null; cat /proc/self/cgroup"), "a longer command skipped the limit"
        hook = h / "my-hook.sh"
        hook.write_text("#!/bin/bash\ncat /proc/self/cgroup\n")
        hook.chmod(0o755)
        assert inside(f"{hook} start"), "an unlisted hook must be contained"
        (h / ".config/session-keeper").mkdir(parents=True)
        (h / ".config/session-keeper/direct-hooks").write_text("my-hook.sh\n")
        assert not inside(f"{hook} start"), "a listed hook should run directly"
        code, out = contain("x='a  b'; echo \"$x\" '$HOME' $((1+1)); exit 7", h)
        assert (code, out) == (7, "a  b $HOME 2\n"), f"command was changed: {code} {out!r}"


OPTIONS = {"case_connection_error_continues_when_online": dict(online=False),
           "case_continue_can_be_turned_off": dict(SESSION_KEEPER_CONTINUE="off")}


def run(name):
    rig = None
    try:
        if name != "case_wrapper":
            rig = Rig(name[5:25].replace("_", "-"), **OPTIONS.get(name, {}))
        globals()[name](rig)
        return name, None
    except Exception as e:
        return name, f"{type(e).__name__}: {e}"
    finally:
        if rig:
            rig.close()


if __name__ == "__main__":
    cases = [n for n in list(globals()) if n.startswith("case_") and all(a in n for a in sys.argv[1:])]
    with ThreadPoolExecutor(5) as ex:
        results = list(ex.map(run, cases))
    for n, err in results:
        print(("FAIL " if err else "ok   ") + n[5:].replace("_", " ") + (f"\n     {err}" if err else ""))
    sys.exit(any(e for _, e in results))
