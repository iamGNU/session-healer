# session-keeper

**Keeps your [Claude Code](https://claude.com/claude-code) sessions alive on Linux.** If one gets killed, it opens again by itself and carries on where it stopped.

Two things usually end a long session: the computer runs out of memory, or the Wi-Fi drops. session-keeper handles both.

| What happens | Without it | With it |
|---|---|---|
| A build or render eats all the RAM | Linux may kill your Claude session, or the whole desktop | Only that one job is stopped. Claude sees that it failed and can try again |
| A session is killed anyway | The work stops until you notice | The session reopens in the same tmux pane and continues |
| The Wi-Fi drops in the middle of a reply | The session sits there with an error | It continues when the network is back |
| The computer restarts | You reopen every session by hand | They reopen after you log in, and wait for you |
| You close a session yourself | It stays closed | It stays closed |

## Who is it for?

- **You leave Claude working** overnight or while you are away, and don't want to come back to a dead session.
- **You run heavy jobs through Claude**, such as Blender renders, big builds, Docker or data scripts, on a normal laptop.
- **You keep several sessions open at once** and memory gets tight.
- **Your Wi-Fi is unreliable**, or you move around with your laptop.
- **You use a remote Linux machine** and want your sessions back after it restarts. Without a desktop, they reopen as soon as you start tmux.

## What you need

- Linux with systemd 254 or newer: Ubuntu 24.04, Fedora 39, Debian 13, or later
- [tmux](https://github.com/tmux/tmux/wiki). **Only sessions inside tmux are reopened**
- Python 3 and Claude Code

It was built and tested on Ubuntu 26.04 with GNOME. Other systems should work but are not tested yet.

## Install

### Option 1: with one script

```bash
git clone https://github.com/iamGNU/session-keeper.git
cd session-keeper
./install.sh
```

To see what it would do first, run `./install.sh --dry-run`.

### Option 2: let Claude do it

Type these two lines in Claude Code:

```
/plugin marketplace add iamGNU/session-keeper
/plugin install session-keeper@session-keeper
```

Then start a new session and say **"set up session-keeper"**. This adds a skill, so Claude can also check it, change the limits and find problems for you later.

### After installing

Restart the Claude sessions that are open, so that they get the memory limit too.

### Extras

| Command | What it adds |
|---|---|
| `./install.sh --cleanup` | Every Sunday, removes old download caches, old system logs and unnamed Docker leftovers. It never touches your projects or conversations |
| `./install.sh --system` | Needs sudo. Adds compressed swap, keeps the Wi-Fi awake, and stops the laptop from sleeping when you close the lid while charging |

## Everyday use

There is nothing to do. Use Claude inside tmux as usual. If you want to look:

```bash
session-keeper status                      # sessions being watched
session-keeper forget all                  # stop watching the current sessions
journalctl --user -u session-keeper -e     # what it did, and why
```

You get a desktop notification each time a session is reopened or continued.

## Please know this before you install

- **It can continue work while you are away.** When a session is cut off in the middle of work, session-keeper sends it a message asking it to go on. That uses your Claude plan as usual. It does this at most 4 times an hour and 12 times a day per session, and never after a restart of the computer.
- **It keeps the options you started Claude with.** A session started with `--dangerously-skip-permissions` is reopened with it too.
- The message tells Claude that it approves nothing new. If Claude was waiting for your answer, it is told to ask again.
- If you had typed something but not sent it, the session is left alone so that your text is not lost.

To reopen sessions but never continue them, run `systemctl --user edit session-keeper`, add these lines, and then run `systemctl --user restart session-keeper && sudo systemctl daemon-reload`:

```ini
[Service]
Environment=SESSION_KEEPER_CONTINUE=off
```

## Change the memory limit

All commands that Claude runs share one limit: they are slowed down at 58% of your RAM and stopped at 70%. To change it, edit `MemoryHigh` and `MemoryMax` in `~/.config/systemd/user/claude-work.slice`, then run:

```bash
systemctl --user daemon-reload && sudo systemctl daemon-reload
```

Updates keep your numbers.

## How it works

1. **`claude-contain`** runs each command Claude starts in its own box, with a shared memory limit. Normally Claude and its commands share one box, and Linux may kill everything in it at once.
2. **`session-keeper`** is a small background service. Claude Code tells it when a session starts and ends. If a session disappears without a proper goodbye, it runs `claude --resume` in the same place.
3. **A few systemd settings** tell Linux to stop a heavy job before it touches your desktop, tmux or Claude, and start tmux when you log in.

Everything goes into your home folder, except for `--system`. The installer makes a backup of `~/.claude/settings.json` before it adds its lines there. session-keeper sends nothing anywhere. It only opens a connection to `api.anthropic.com` to see whether you are online.

## If something is wrong

| Problem | What to do |
|---|---|
| A job ends with exit code 137 or 143 | It probably hit the memory limit. Run fewer jobs at once, or raise the limit |
| A session did not come back | Was it inside tmux? Look at `journalctl --user -u session-keeper -e` |
| Hooks of your own feel slower | Put their file names in `~/.config/session-keeper/direct-hooks`, one per line |
| You use a gateway instead of Anthropic's API | Set `SESSION_KEEPER_API=host:port` the same way as `SESSION_KEEPER_CONTINUE` above |

## Remove it

```bash
./install.sh --uninstall
```

## For developers

`tests/run.py` runs the real scripts against a stand-in for Claude, on a separate tmux server. It takes about 20 seconds and does not touch your sessions. session-keeper reads some of Claude Code's own files, which may change in a new version, so please [open an issue](https://github.com/iamGNU/session-keeper/issues) if an update breaks it.

[MIT license](LICENSE). This is an independent project, not made or supported by Anthropic.
