# session-keeper

[![test](https://github.com/iamGNU/session-keeper/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/iamGNU/session-keeper/actions)

**Keeps your [Claude Code](https://claude.com/claude-code) sessions alive on Linux, Mac and Windows.** If one gets killed, it opens again by itself and carries on where it stopped.

Two things usually end a long session: the computer runs out of memory, or the Wi-Fi drops. session-keeper handles both.

| What happens | Without it | With it |
|---|---|---|
| A build or render eats all the RAM | The computer may kill your Claude session, or freeze | Only that one job is stopped. Claude sees that it failed and can try again |
| A session is killed anyway | The work stops until you notice | The session reopens and continues |
| The Wi-Fi drops in the middle of a reply | The session sits there with an error | It continues when the network is back |
| The computer restarts | You reopen every session by hand | They reopen, and wait for you |
| You close a session yourself | It stays closed | It stays closed |

## Who is it for?

- **You leave Claude working** overnight or while you are away, and don't want to come back to a dead session.
- **You run heavy jobs through Claude**, such as Blender renders, big builds, Docker or data scripts, on a normal laptop.
- **You keep several sessions open at once** and memory gets tight.
- **Your Wi-Fi is unreliable**, or you move around with your laptop.
- **You use a remote machine** and want your sessions back after it restarts.

## What you need

| | Linux | Mac | Windows |
|---|---|---|---|
| System | systemd 254 or newer: Ubuntu 24.04, Fedora 39, Debian 13, or later | A recent macOS | Windows 10 or 11 |
| Also needed | Python 3 and [tmux](https://github.com/tmux/tmux/wiki) | Python 3 and tmux (`brew install tmux`) | Python 3 (`winget install Python.Python.3.13`) |
| Which sessions are reopened | Those inside tmux | Those inside tmux | Those in a terminal window |
| Where they reopen | In the same tmux pane | In the same tmux pane | In a new tab of Windows Terminal |
| After a restart | When you log in. Without a desktop, when you start tmux | When you start tmux | When you log in |
| When memory runs out | Linux itself stops the job, at a fixed limit | session-keeper checks every 2 seconds and stops the biggest job | Same as on a Mac |

The memory protection is strongest on Linux. On Mac and Windows, a job that fills the memory within a second or two can be faster than the check.

**How well is it tested?** It is in daily use on Ubuntu 26.04. On Ubuntu 24.04, macOS (Apple chip) and Windows, [automatic tests](https://github.com/iamGNU/session-keeper/actions) install it, kill the real Claude Code in the middle of work, and check that it comes back and continues. Intel Macs are not tested, and nobody has used it for long on a Mac or on Windows yet, so please [tell me](https://github.com/iamGNU/session-keeper/issues) how it goes.

## Install

### Option 1: with one script

```bash
git clone https://github.com/iamGNU/session-keeper.git
cd session-keeper
./install.sh
```

On Windows, use this in PowerShell instead of the last line:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

To see what it would do first, add `--dry-run` (on Windows `-DryRun`).

### Option 2: let Claude do it

Type these two lines in Claude Code:

```
/plugin marketplace add iamGNU/session-keeper
/plugin install session-keeper@session-keeper
```

Then start a new session and say **"set up session-keeper"**. This adds a skill, so Claude can also check it, change the limits and find problems for you later.

### After installing

Restart the Claude sessions that are open, so that they get the memory limit too.

### Extras, only for Linux

| Command | What it adds |
|---|---|
| `./install.sh --cleanup` | Every Sunday, removes old download caches, old system logs and unnamed Docker leftovers. It never touches your projects or conversations |
| `./install.sh --system` | Needs sudo. Adds compressed swap, keeps the Wi-Fi awake, and stops the laptop from sleeping when you close the lid while charging |

## Everyday use

There is nothing to do. Use Claude as usual, on Linux and Mac inside tmux. If you want to look:

```bash
session-keeper status                      # sessions being watched
session-keeper forget all                  # stop watching the current sessions
```

What it did, and why, is in its log:

| | |
|---|---|
| Linux | `journalctl --user -u session-keeper -e` |
| Mac | `~/Library/Logs/session-keeper.log` |
| Windows | `%USERPROFILE%\.local\state\session-keeper\keeper.log` |

On Linux and Mac you also get a notification each time a session is reopened or continued.

## Please know this before you install

- **It can continue work while you are away.** When a session is cut off in the middle of work, session-keeper sends it a message asking it to go on. That uses your Claude plan as usual. It does this at most 4 times an hour and 12 times a day per session, and never after a restart of the computer.
- **It keeps the options you started Claude with.** A session started with `--dangerously-skip-permissions` is reopened with it too.
- The message tells Claude that it approves nothing new. If Claude was waiting for your answer, it is told to ask again.
- If you had typed something but not sent it, the session is left alone so that your text is not lost.

## Options

Make the file `.config/session-keeper/options` in your home folder, write one option per line, and run `session-keeper restart`.

| Option | What it does |
|---|---|
| `CONTINUE=off` | Reopens sessions, but never tells them to continue |
| `MEMORY=60` | Mac and Windows: how much of the RAM Claude's commands may use together, in percent. Normally 70 |
| `API=host:port` | For people who use a gateway: what to reach before continuing |

### The memory limit on Linux

All commands that Claude runs share one limit: they are slowed down at 58% of your RAM and stopped at 70%. To change it, edit `MemoryHigh` and `MemoryMax` in `~/.config/systemd/user/claude-work.slice`, then run:

```bash
systemctl --user daemon-reload && sudo systemctl daemon-reload
```

Updates keep your numbers.

## How it works

**`session-keeper`** is a small background program. Claude Code tells it when a session starts and ends. If a session disappears without a proper goodbye, it runs `claude --resume` for it.

The memory protection depends on the system:

- **Linux:** `claude-contain` runs each command Claude starts in its own box, with a shared memory limit. Normally Claude and its commands share one box, and Linux may kill everything in it at once. A few systemd settings also tell Linux to stop a heavy job before it touches your desktop, tmux or Claude.
- **Mac and Windows:** `session-keeper` adds up the memory of everything Claude started. If that is over the limit, or the computer is almost out of memory, it stops the biggest job. It never stops Claude itself or programs that you started.

Everything goes into your home folder, except for `--system`. On Windows there is also one entry in your list of programs that start at login. The installer makes a backup of `~/.claude/settings.json` before it adds its lines there. session-keeper sends nothing anywhere. It only opens a connection to `api.anthropic.com` to see whether you are online.

## If something is wrong

| Problem | What to do |
|---|---|
| A command of Claude was killed (exit code 137 or 143) | It probably hit the memory limit. Look in the log, then run fewer jobs at once, or raise the limit |
| A session did not come back | On Linux and Mac: was it inside tmux? Then look in the log |
| Linux: hooks of your own feel slower | Put their file names in `~/.config/session-keeper/direct-hooks`, one per line |

## Remove it

```bash
./install.sh --uninstall
```

On Windows: `powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall`

## For developers

`tests/run.py` runs the real scripts against a stand-in for Claude. It takes about 10 seconds and does not touch your sessions. With `--real` it also uses the real Claude Code with a fake API, so it needs no account. session-keeper reads some of Claude Code's own files, which may change in a new version, so please [open an issue](https://github.com/iamGNU/session-keeper/issues) if an update breaks it.

[MIT license](LICENSE). This is an independent project, not made or supported by Anthropic.
