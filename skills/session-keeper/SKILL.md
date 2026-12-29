---
name: session-keeper
description: Install, check, tune, troubleshoot or remove session-keeper, which keeps Claude Code sessions alive on Linux by capping the memory of commands Claude runs and by reopening and continuing killed sessions in tmux. Use when the user says "set up session-keeper", when Claude sessions die, close or disappear because of low memory, a crash, a restart or lost Wi-Fi, when a session did not come back or was continued unexpectedly, when a command ends with exit code 137 or 143 or "Terminated", or when the user wants to change the memory limit.
---

# session-keeper

Parts, all in the user's home folder:

| Part | Where |
|---|---|
| Wrapper that puts each command in a memory-capped scope | `~/.local/bin/claude-contain`, set as `CLAUDE_CODE_SHELL_PREFIX` in `~/.claude/settings.json` |
| Watcher that reopens and continues sessions | `~/.local/bin/session-keeper`, `session-keeper.service`, hooks SessionStart, SessionEnd and Stop |
| Memory limit shared by all commands | `~/.config/systemd/user/claude-work.slice` |
| tmux started at login | `tmux-server.service` |
| State | `~/.local/state/session-keeper` |

## Install or update

1. Find the installer. It is `${CLAUDE_SKILL_DIR}/../../install.sh` when this skill came as a plugin. If that file does not exist, clone `https://github.com/iamGNU/session-keeper.git` into a folder the user agrees to and use the `install.sh` in it.
2. Run it with `--dry-run` and tell the user in a few lines what it will change. Say clearly that it can send a "continue" message to a session that was cut off mid-work while they are away, which uses their plan, and that it keeps start options such as `--dangerously-skip-permissions`.
3. Ask which extras they want: `--cleanup` (weekly cache cleaning) and `--system` (sudo: compressed swap, Wi-Fi power saving off, no suspend on lid close while charging). Do not add them unasked.
4. Run it. `--system` asks for a password, so let the user run that one themselves in a terminal.
5. If it prints a line that starts with `!`, deal with it or pass it on.
6. Check it (below), then tell the user to restart the sessions that are open.

## Check

```bash
systemctl --user is-active session-keeper
systemctl --user is-enabled tmux-server.service
session-keeper status
grep -o claude-work.slice /proc/self/cgroup     # run by Claude in a NEW session: must print the name
oomctl | grep -A20 'Memory Pressure Monitored'  # should list user@UID.service and claude-work.slice
```

## Find out what happened

- **What the keeper did:** `journalctl --user -u session-keeper --since today`
- **What ran out of memory:** `journalctl --since today | grep -Ei 'oomd.*killed|out of memory|oom-kill'`. A kill in `claude-work.slice/run-….scope` is the limit doing its job: only that command died. A kill in `tmux-spawn-….scope` took a session with it.
- **Exit code 137 or 143:** probably the limit. Confirm it in the log above, then run fewer jobs in parallel. Raise the limit only if the machine has memory to spare.
- **A session did not come back:** it was not in tmux, it was closed with `/exit` or by closing its pane, it had no messages yet, or it reached 6 reopens in an hour. Get it back with `claude --resume <id>` in its folder.
- **A session came back but waits:** normal if it had finished its work, after a restart of the computer, or with `SESSION_KEEPER_CONTINUE=off`.

## Change

- **Memory limit:** edit `MemoryHigh` and `MemoryMax` in `claude-work.slice`. Leave at least 3 GB for the desktop and the sessions.
- **Never continue by itself:** `Environment=SESSION_KEEPER_CONTINUE=off` under `[Service]` in a drop-in for `session-keeper.service`, then restart the service.
- **After every `systemctl --user daemon-reload`, `enable`, `disable` or `edit`, also run `sudo systemctl daemon-reload`.** Without it systemd-oomd stops watching the login session until the next restart.
- Never name a unit `tmux.service`: the tmux-continuum plugin disables a unit of that name every time tmux starts.

## Remove

Run `install.sh --uninstall`. It leaves a harmless `~/.local/bin/claude-contain`, because sessions that are still open call it. Delete that file once they are closed.
