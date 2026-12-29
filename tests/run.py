#!/usr/bin/python3 -I
"""Tests the healer with a stand-in for Claude, on its own tmux server and in its own home folder.

Your real sessions, settings and tmux are not touched, and nothing is sent to Anthropic.
Works on Linux, macOS (both need tmux) and Windows, where it opens a few console windows.
The cases run side by side. To run some of them, give a part of their name.
With --real there is one more case, with the real Claude Code and a fake API (tests/fake_api.py).
"""
import json, os, re, shutil, signal, socket, subprocess, sys, tempfile, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import fake_api

WIN, MAC = os.name == "nt", sys.platform == "darwin"
PY = [sys.executable, "-I", "-X", "utf8"]
HEALER, CONTAIN = ROOT / "scripts/session-healer", ROOT / "scripts/claude-contain"

# Behaves like Claude as far as the healer can see: process name, hooks, transcript, status file, prompt.
FAKE = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
args, home = sys.argv[1:], Path.home()
PY = os.environ["FAKE_PY"]      # its own sys.executable is wrong, as it runs under the name claude
sid = args[args.index("--resume") + 1] if "--resume" in args else os.environ["FAKE_SID"]
rest = args[args.index("--resume") + 2:] if "--resume" in args else []
prompt = rest[0] if rest and not rest[0].startswith("--") else ""
tr = home / f".claude/projects/p/{sid}.jsonl"
tr.parent.mkdir(parents=True, exist_ok=True)
def hook(ev, **kw):
    subprocess.run([PY, "-I", "-X", "utf8", os.environ["FAKE_HEALER"], "hook"], text=True,
                   input=json.dumps(dict(hook_event_name=ev, session_id=sid, transcript_path=str(tr), cwd=os.getcwd(), **kw)))
def log(d):
    with open(tr, "a") as f: f.write(json.dumps(d) + "\n")
def status(s):
    p = home / f".claude/sessions/{os.getpid()}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dict(pid=os.getpid(), sessionId=sid, cwd=os.getcwd(), status=s, statusUpdatedAt=int(time.time() * 1000))))
HOG = "import subprocess, sys; subprocess.call([sys.executable, '-c', 'import os, time; x = os.urandom(1 << 20) * %d; time.sleep(60)'])"
def job(mb):
    p = subprocess.Popen([PY, "-c", HOG % mb])
    got("job", p.pid)
def got(kind, text):
    with open(home / "got.log", "a") as f: f.write(json.dumps([sid, kind, text]) + "\n")
def turn(text):
    log(dict(type="user", message=dict(content=text)))
    if text == "work": status("busy"); return
    if text == "neterr": log(dict(type="assistant", isApiErrorMessage=True, error="server_error", message={}))
    else: log(dict(type="assistant", message=dict(stop_reason="end_turn")))
    status("idle")
got("start", prompt)
if not (home / "no-start-hook").exists(): hook("SessionStart")
status("idle")
if prompt: turn(prompt)
while True:
    print("\u276f ", end="", flush=True)
    ln = sys.stdin.readline()
    if not ln: break
    ln = ln.strip()
    if ln == "/exit": hook("SessionEnd", reason="prompt_input_exit"); break
    if ln.startswith("job "): job(int(ln[4:])); continue
    if ln: got("typed", ln); turn(ln)
'''


class Rig:
    """One isolated home folder, tmux server and healer."""

    def __init__(self, name, online=True, **env):
        self.home = Path(tempfile.mkdtemp(prefix=f"healer-test-{name}-"))
        self.sock, self.log = f"healer-test-{name}-{os.getpid()}", self.home / "healer.log"
        self.net = socket.socket()
        self.net.bind(("127.0.0.1", 0))
        if online:
            self.net.listen(50)
        (self.home / "fake.py").write_text(FAKE, encoding="utf-8")
        (self.home / "work").mkdir()
        (self.home / ".bashrc").write_text("PS1='$ '\n")
        claude = self.stand_in()
        self.env = dict(self.base_env(), **{"SESSION_HEALER_CLAUDE": str(claude), "SESSION_HEALER_TERMINAL": "window", **env},
                        FAKE_PY=sys.executable, FAKE_HEALER=str(HEALER), SESSION_HEALER_TMUX=f"-L {self.sock} -f /dev/null",
                        SESSION_HEALER_STATE=str(self.home / "state"),
                        SESSION_HEALER_API=f"127.0.0.1:{self.net.getsockname()[1]}", SESSION_HEALER_TICK="0.4",
                        SESSION_HEALER_GRACE="1.5", SESSION_HEALER_SETTLE="2")
        self.api = fake_api.start(self.home, [self.home / "work"]) if "SESSION_HEALER_CLAUDE" in env else None
        self.server()
        self.start_healer()

    def start_healer(self):
        self.healer = subprocess.Popen(PY + [str(HEALER), "run"], env=self.env, stdout=open(self.log, "w"), stderr=subprocess.STDOUT)

    def stand_in(self):
        claude, start = self.home / "claude", f"exec -a claude {' '.join(PY)} {self.home}/fake.py"
        if MAC:              # Python does not keep the name there, so look like the Claude that npm used to install
            (self.home / "claude-code").mkdir()
            shutil.copy(self.home / "fake.py", self.home / "claude-code/cli.py")
            start = f"exec {sys.executable} -I {self.home}/claude-code/cli.py"
        claude.write_text(f'#!/bin/bash\n{start} "$@"\n')
        claude.chmod(0o755)
        return claude

    def base_env(self):
        keep = {k: os.environ[k] for k in ("PATH", "XDG_RUNTIME_DIR", "USER") if k in os.environ}
        return dict(keep, HOME=str(self.home), SHELL="/bin/bash", TERM="xterm-256color", LANG="en_US.UTF-8" if MAC else "C.UTF-8",
                    DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent")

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
        if text:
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
            rows = [json.loads(x) for x in (self.home / "got.log").read_text(encoding="utf-8").splitlines()]
        except OSError:
            rows = []
        return [r[2] for r in rows if kind in (None, r[1])]

    def entries(self):
        for p in (self.home / "state").glob("*-*.json"):
            try:
                yield p, json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue

    def pid(self, sid="s1"):
        return next((d["pid"] for _, d in self.entries() if d["sid"] == sid and running(d["pid"])), None)

    def kill(self, sid="s1"):
        os.kill(self.pid(sid), signal.SIGTERM if WIN else signal.SIGKILL)       # on Windows this ends it at once

    def close_pane(self, pane):
        self.tmux("kill-pane", "-t", pane)

    def open_real(self, sid):
        pane = self.tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "base:", "-c", str(self.home / "work"))
        time.sleep(0.5)
        self.type(pane, f"claude --session-id {sid}")
        self.reopened(sid)
        return pane

    def reopened(self, sid):
        self.wait(lambda: self.pid(sid), "real Claude is running", 45 if os.environ.get("CI") else 15)
        time.sleep(4)                                # until its prompt is ready

    def place(self, sid):
        """Where to type for a session."""
        return next(d["pane"] for _, d in self.entries() if d["sid"] == sid and d["pid"] == self.pid(sid))

    def said(self):
        return self.log.read_text(encoding="utf-8", errors="replace")

    def screens(self):
        """For the message when a case fails."""
        panes = self.tmux("list-panes", "-a", "-F", "#{pane_id}").split()
        return "\n".join(f"--- screen of {p}\n" + self.tmux("capture-pane", "-p", "-t", p) for p in panes)

    def wait(self, cond, what, secs=20):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return
            time.sleep(0.2)
        raise AssertionError(f"timed out: {what}\nhealer said:\n{self.said()}\nstand-in got: {self.got()}\n{self.screens()}")

    def stays(self, cond, what, secs=6):
        end = time.time() + secs
        while time.time() < end:
            assert cond(), f"{what}\nhealer said:\n{self.said()}\nstand-in got: {self.got()}\n{self.screens()}"
            time.sleep(0.2)

    def close(self):
        self.healer.kill()
        self.healer.wait()
        self.tmux("kill-server")
        self.net.close()
        shutil.rmtree(self.home, ignore_errors=True)


class WindowsRig(Rig):
    """The same with console windows in place of tmux."""

    def stand_in(self):
        # as npm installs Claude: a .cmd file that starts the real program
        (self.home / "start.py").write_text("import subprocess, sys\nsys.exit(subprocess.Popen(['claude', '-I', '-X', 'utf8', "
                                            f"{str(self.home / 'fake.py')!r}] + sys.argv[1:], executable=sys.executable).wait())\n")
        claude = self.home / "claude.cmd"
        claude.write_text(f'@"{sys.executable}" -I -X utf8 "{self.home}\\start.py" %*\n')
        return claude

    def base_env(self):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "SESSION_HEALER"))}
        return dict(env, USERPROFILE=str(self.home), HOME=str(self.home))

    def server(self):
        pass

    def open(self, sid="s1"):
        # the first cmd ends at once, so the second one stands alone like a shell in its own window
        subprocess.run(f'cmd /c start "{sid}" cmd /k ""{self.home}\\claude.cmd" --model test"', env=dict(self.env, FAKE_SID=sid), cwd=self.home / "work")
        self.wait(lambda: self.pid(sid), "stand-in started")
        time.sleep(1)
        return next(d for _, d in self.entries() if d["sid"] == sid)

    def open_real(self, sid):
        subprocess.run(f'cmd /c start "real" cmd /k claude --session-id {sid}', env=self.env, cwd=self.home / "work")
        self.reopened(sid)
        return self.place(sid)

    def place(self, sid):
        return dict(sid=sid)

    def type(self, pane, text, enter=True):
        r = subprocess.run(PY + [str(HEALER), "console", str(self.pid(pane["sid"])), text, "always"] + ([] if enter else ["noenter"]), env=self.env)
        assert r.returncode == 0, f"could not type into the window: {r.returncode}"

    def close_pane(self, pane):
        assert pane["shell"], pane
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pane["shell"][0])], capture_output=True)

    def said(self):
        try:
            return (self.home / "state/healer.log").read_text(encoding="utf-8")
        except OSError:
            return super().said()

    def screens(self):
        out = ""
        for _, d in self.entries():
            r = subprocess.run(PY + [str(HEALER), "screen", str(d["pid"])], env=self.env, capture_output=True, text=True, encoding="utf-8")
            out += f"--- screen of {d['pid']}\n{r.stdout}\n"
        return out

    def close(self):
        self.healer.kill()
        self.healer.wait()
        for _, d in list(self.entries()):
            for pid in [d["pid"], (d.get("shell") or [None])[0]]:
                if pid:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        self.net.close()
        time.sleep(0.5)
        shutil.rmtree(self.home, ignore_errors=True)


def running(pid):
    if WIN:
        return f'"{pid}"' in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True).stdout
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def total_ram():
    if WIN:
        return int(subprocess.run(["powershell", "-NoProfile", "-c", "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"], capture_output=True, text=True).stdout)
    return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) if MAC else 0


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
    assert r.got("start")[1].startswith("[Automatic message from session-healer"), r.got()
    r.wait(r.pid, "registered again")
    flags = next(d["flags"] for _, d in r.entries() if d["pid"] == r.pid())
    assert flags == ["--model", "test"], f"start options were lost: {flags}"


def case_restart_of_the_computer_reopens_but_waits(r):
    p = r.open()
    r.send(p, "work")
    r.healer.kill()                                  # as in a restart: everything is gone ...
    r.healer.wait()
    r.kill()
    time.sleep(0.5)
    for f, d in list(r.entries()):                   # ... and what is left on disk is from an earlier start
        f.write_text(json.dumps(dict(d, boot="earlier", server="earlier")), encoding="utf-8")
    r.start_healer()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    assert r.got("start")[1] == "", "must not be told to continue after a restart"


def case_exit_stays_closed(r):
    p = r.open()
    r.send(p, "hello")
    r.type(p, "/exit")
    r.stays(lambda: len(r.got("start")) == 1, "a session closed with /exit was reopened")


def case_closed_pane_stays_closed(r):
    p = r.open()
    r.send(p, "hello")
    r.close_pane(p)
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
    assert "left alone" in r.said(), r.said()


def case_continue_can_be_turned_off(r):
    p = r.open()
    r.send(p, "work")
    r.kill()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    assert r.got("start")[1] == "", r.got()


def case_session_that_did_not_report_is_found(r):
    (r.home / "no-start-hook").touch()                 # the hook failed or ran out of time
    p = r.open()
    assert "had not reported" in r.said(), r.said()
    r.send(p, "work")
    r.kill()
    r.wait(lambda: len(r.got("start")) == 2, "reopened")
    r.wait(r.pid, "found again")


def case_forgotten_session_stays_forgotten(r):
    p = r.open()
    r.send(p, "hello")
    pid = r.pid()
    subprocess.run(PY + [str(HEALER), "forget", "all"], env=r.env, check=True)
    time.sleep(2)
    assert "s1" not in subprocess.run(PY + [str(HEALER), "status"], env=r.env, capture_output=True, text=True).stdout
    os.kill(pid, signal.SIGTERM if WIN else signal.SIGKILL)
    r.stays(lambda: len(r.got("start")) == 1, "a forgotten session was reopened")
    assert not list(r.entries()), "its note was left behind"


def case_guard_stops_only_the_biggest_job(r):
    p = r.open()
    r.type(p, "job 20")
    r.wait(lambda: len(r.got("job")) == 1, "small job started")
    r.type(p, "job 900")
    r.wait(lambda: len(r.got("job")) == 2, "big job started")
    small, big = r.got("job")
    r.wait(lambda: not running(big), "big job was stopped")
    time.sleep(3)
    assert running(small), "the small job was stopped too"
    assert r.pid() and len(r.got("start")) == 1, "the session was stopped too"
    assert "stopped a job that took" in r.said()


def real(r):
    """What the real cases share: installed hooks, and ways to ask and to look at what the API was asked."""
    subprocess.run(PY + [str(HEALER), "settings", "add"], env=r.env, check=True, capture_output=True)
    if not WIN:                                      # the hooks of an installed healer point here
        (r.home / ".local/bin").mkdir(parents=True)
        for f in HEALER, CONTAIN:
            (r.home / ".local/bin" / f.name).symlink_to(f)

    def say(pane, text):
        r.type(pane, text, enter=False)
        time.sleep(1)
        r.type(pane, "" if not WIN else " ")

    return say, lambda text: [u for u in r.api.seen if u and text in u[-1]], str(uuid.uuid4())


def case_real_claude_cut_off(r):
    """A server error ends the reply: once with an empty prompt, once with unsent text in it."""
    say, asked, sid = real(r)
    p = r.open_real(sid)
    say(p, "please BREAK")
    r.wait(lambda: asked("Automatic message from session-healer"), "continued after the error", 30)
    assert "connection error" in asked("Automatic message")[-1][-1]
    time.sleep(3)
    say(p, "again BREAK")
    r.type(p, "my draft", enter=False)
    r.wait(lambda: "left alone" in r.said(), "noticed the unsent text", 30)
    time.sleep(1)
    assert len(asked("Automatic message")) == 1, "typed over the user's draft"
    assert re.search(r"[\u276f>]\s*my draft\s", r.screens()), f"the draft was changed\n{r.screens()}"


def case_real_claude_killed(r):
    """Killed while idle, killed in the middle of work, closed with /exit."""
    say, asked, sid = real(r)
    p = r.open_real(sid)
    say(p, "first question")
    r.wait(lambda: asked("first question"), "real Claude asked the API")
    time.sleep(3)
    r.kill(sid)
    old = r.reopened(sid)
    say(r.place(sid), "second question")
    r.wait(lambda: asked("second question"), "it works after being reopened")
    assert any("first question" in u for u in asked("second question")[-1]), "the conversation was lost"
    assert not asked("Automatic message"), "must not be told to continue"
    say(r.place(sid), "please STALL")
    r.wait(lambda: asked("STALL"), "in the middle of work")
    time.sleep(3)
    r.kill(sid)
    r.wait(lambda: asked("Automatic message from session-healer"), "continued by itself", 40)
    time.sleep(3)
    r.reopened(sid)
    n = r.said().count("reopened")
    say(r.place(sid), "/exit")
    r.wait(lambda: not r.pid(sid), "closed with /exit")
    r.stays(lambda: r.said().count("reopened") == n and not r.pid(sid), "reopened after /exit")


def contain(cmd, home):
    env = dict(os.environ, HOME=str(home))
    # start from outside the slice, also when these tests are run by a contained Claude
    r = subprocess.run(["systemd-run", "--user", "--pipe", "--wait", "--quiet", "--collect", "--expand-environment=no",
                        f"--setenv=HOME={env['HOME']}", "--", str(CONTAIN), cmd], capture_output=True, text=True)
    return r.returncode, r.stdout


def case_wrapper(_):
    with tempfile.TemporaryDirectory(prefix="healer-test-") as h:
        h = Path(h)
        inside = lambda c: "claude-work.slice" in contain(c, h)[1]
        assert inside("cat /proc/self/cgroup"), "a normal command was not contained"
        assert inside(": session-healer; cat /proc/self/cgroup"), "mentioning the healer skipped the limit"
        assert inside(f"{HEALER} --help 2>/dev/null; cat /proc/self/cgroup"), "a longer command skipped the limit"
        hook = h / "my-hook.sh"
        hook.write_text("#!/bin/bash\ncat /proc/self/cgroup\n")
        hook.chmod(0o755)
        assert inside(f"{hook} start"), "an unlisted hook must be contained"
        (h / ".config/session-healer").mkdir(parents=True)
        (h / ".config/session-healer/direct-hooks").write_text("my-hook.sh\n")
        assert not inside(f"{hook} start"), "a listed hook should run directly"
        code, out = contain("x='a  b'; echo \"$x\" '$HOME' $((1+1)); exit 7", h)
        assert (code, out) == (7, "a  b $HOME 2\n"), f"command was changed: {code} {out!r}"


OPTIONS = {"case_connection_error_continues_when_online": dict(online=False),
           "case_continue_can_be_turned_off": dict(SESSION_HEALER_CONTINUE="off")}
SKIP = {"case_wrapper": WIN or MAC, "case_guard_stops_only_the_biggest_job": not (WIN or MAC), "case_tmux_server_killed_comes_back": WIN,
        "case_real_claude_cut_off": "--real" not in sys.argv, "case_real_claude_killed": "--real" not in sys.argv}


def run(name):
    rig = None
    try:
        if name != "case_wrapper":
            extra = dict(SESSION_HEALER_MEMORY=str(50e9 / total_ram())) if "guard" in name else {}      # a limit of 500 MB
            if "real" in name:
                extra = dict(SESSION_HEALER_CLAUDE="claude")
            rig = (WindowsRig if WIN else Rig)(name[5:25].replace("_", "-"), **OPTIONS.get(name, {}), **extra)
        globals()[name](rig)
        return name, None
    except Exception as e:
        return name, f"{type(e).__name__}: {e}"
    finally:
        if rig:
            rig.close()


if __name__ == "__main__":
    cases = [n for n in list(globals()) if n.startswith("case_") and not SKIP.get(n) and all(a in n for a in sys.argv[1:] if a[0] != "-")]
    with ThreadPoolExecutor(len(cases)) as ex:
        results = list(ex.map(run, cases))
    for n, err in results:
        print(("FAIL " if err else "ok   ") + n[5:].replace("_", " ") + (f"\n     {err}" if err else ""))
    sys.exit(any(e for _, e in results))
