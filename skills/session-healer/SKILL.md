---
name: session-healer
description: Install, check, tune, troubleshoot or remove session-healer, which keeps Claude Code sessions alive on Linux, macOS and Windows by limiting the memory of commands Claude runs and by reopening and continuing sessions that were killed or cut off. It was called session-keeper before. Use when the user says "set up session-healer" or "set up Session Healer", when Claude sessions die, close or disappear because of low memory, a crash, a restart or lost Wi-Fi, when a session did not come back or was continued unexpectedly, when a command ends with exit code 137 or 143 or "Terminated", or when the user wants to change the memory limit.
---

# Session Healer

It has one watcher for all systems, `session-healer`, which Claude Code's hooks SessionStart, SessionEnd and Stop report to. Its state is in `~/.local/state/session-healer`, its options in `~/.config/session-healer/options`.

| | Linux | macOS | Windows |
|---|---|---|---|
| Program | `~/.local/bin/session-healer` | the same | `%USERPROFILE%\.local\bin\session-healer.py` and `.cmd` |
| Started by | `session-healer.service` (systemd, user) | `~/Library/LaunchAgents/com.github.iamgnu.session-healer.plist` | registry `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` |
| Log | `journalctl --user -u session-healer` | `~/Library/Logs/session-healer.log` | `%USERPROFILE%\.local\state\session-healer\healer.log` |
| Sessions it watches | in tmux | in tmux | in a terminal window |
| Memory limit | `claude-contain` (set as `CLAUDE_CODE_SHELL_PREFIX`) puts each command in `claude-work.slice` | the watcher stops the biggest job | the watcher stops the biggest job |

## Install or update

1. Find the installer. It is `${CLAUDE_SKILL_DIR}/../../install.sh` when this skill came as a plugin, and `install.ps1` next to it for Windows. If that file does not exist, clone `https://github.com/iamGNU/session-healer.git` into a folder the user agrees to and use the one in it. On Windows run it with `powershell -ExecutionPolicy Bypass -File install.ps1`; its options are `-DryRun` and `-Uninstall`.
2. Run it with `--dry-run` and tell the user in a few lines what it will change. Say clearly that it can send a "continue" message to a session that was cut off mid-work while they are away, which uses their plan, and that it keeps start options such as `--dangerously-skip-permissions`.
3. Linux only: ask which extras they want: `--cleanup` (weekly cache cleaning) and `--system` (sudo: compressed swap, Wi-Fi power saving off, no suspend on lid close while charging). Do not add them unasked.
4. Run it. `--system` asks for a password, so let the user run that one themselves in a terminal.
5. If it prints a line that starts with `!`, deal with it or pass it on.
6. Check it (below), then, on Linux, tell the user to restart the sessions that are open, so that they get the memory limit.

## Check

On every system, `session-healer status` must list the open sessions as `running`, and the log must end without errors. On Linux also:

```bash
systemctl --user is-active session-healer
systemctl --user is-enabled tmux-server.service
grep -o claude-work.slice /proc/self/cgroup     # run by Claude in a NEW session: must print the name
oomctl | grep -A20 'Memory Pressure Monitored'  # should list user@UID.service and claude-work.slice
```

## Find out what happened

- **What the healer did:** its log, see the table above.
- **What ran out of memory, macOS and Windows:** look for `stopped a job that took` in the log. It names the command and its size.
- **What ran out of memory, Linux:** `journalctl --since today | grep -Ei 'oomd.*killed|out of memory|oom-kill'`. A kill in `claude-work.slice/run-….scope` is the limit doing its job: only that command died. A kill in `tmux-spawn-….scope` took a session with it.
- **Exit code 137 or 143:** probably the limit. Confirm it in the log above, then run fewer jobs in parallel. Raise the limit only if the machine has memory to spare.
- **A session did not come back:** it was not in tmux (Linux, macOS), it was closed with `/exit` or by closing its pane or tab, it had no messages yet, or it reached 6 reopens in an hour. Get it back with `claude --resume <id>` in its folder.
- **A session came back but waits:** normal if it had finished its work, after a restart of the computer, or with the option `CONTINUE=off`.
- **"its prompt is not empty: left alone" in the log:** the user had typed something and not sent it. They can send it, or ask Claude to go on.

## Change

Options go into `~/.config/session-healer/options`, one per line. Run `session-healer restart` afterwards.

- **Never continue by itself:** `CONTINUE=off`
- **Memory limit, macOS and Windows:** `MEMORY=60` (percent of RAM for all commands together, normally 70)
- **Memory limit, Linux:** edit `MemoryHigh` and `MemoryMax` in `claude-work.slice`. Leave at least 3 GB for the desktop and the sessions.
- **Linux, after every `systemctl --user daemon-reload`, `enable`, `disable` or `edit`, also run `sudo systemctl daemon-reload`.** Without it systemd-oomd stops watching the login session until the next restart.
- Linux: never name a unit `tmux.service`: the tmux-continuum plugin disables a unit of that name every time tmux starts.

## Remove

Run `install.sh --uninstall`, or `install.ps1 -Uninstall` on Windows. On Linux it leaves a harmless `~/.local/bin/claude-contain`, because sessions that are still open call it. Delete that file once they are closed.
