#!/bin/bash
# session-keeper installer. Run it as your normal user, not with sudo.
#
#   ./install.sh                 install, or update an existing install
#   ./install.sh --cleanup       also clean caches and temporary files once a week
#   ./install.sh --system        also change system settings (uses sudo): compressed swap,
#                                Wi-Fi stays awake, closing the lid while charging does not suspend
#   ./install.sh --uninstall     remove everything this script installed
#   ./install.sh --dry-run ...   only show what would happen
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
bin=$HOME/.local/bin units=$HOME/.config/systemd/user skill=$HOME/.claude/skills/session-keeper
settings=$HOME/.claude/settings.json
dry='' cleanup='' system='' uninstall=''

for a in "$@"; do
  case $a in
    --cleanup) cleanup=1 ;;
    --system) system=1 ;;
    --uninstall) uninstall=1 ;;
    --dry-run) dry=1 ;;
    -h | --help) sed -n '2,10s/^# \{0,1\}//p' "$0"; exit ;;
    *) echo "unknown option: $a (see --help)" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
die() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }
do_() { if [[ $dry ]]; then say "  would run: $*"; else "$@"; fi; }
put() { # put MODE SOURCE TARGET
  cmp -s "$2" "$3" && return
  if [[ $dry ]]; then say "  would write: $3"; return; fi
  mkdir -p "$(dirname "$3")"
  install -m "$1" "$2" "$3.new" && mv "$3.new" "$3" # in one step: running sessions use these files
  say "  $3"
}

# Add (or remove) our two settings and three hooks in Claude Code's settings.json.
edit_settings() {
  python3 -I - "$1" "$settings" "$bin" "$dry" <<'PY'
import json, os, shutil, sys, time
what, path, bin_, dry = sys.argv[1:]
path = os.path.realpath(path)
prefix, hook = bin_ + "/claude-contain", "$HOME/.local/bin/session-keeper hook"
try:
    text = open(path).read()
except FileNotFoundError:
    text = ""
try:
    d = json.loads(text or "{}")
except ValueError as e:
    sys.exit(f"Stopped: {path} is not valid JSON ({e}). Nothing in it was changed.")
before = json.dumps(d)
env, hooks = d.setdefault("env", {}), d.setdefault("hooks", {})
if what == "add":
    old = env.setdefault("CLAUDE_CODE_SHELL_PREFIX", prefix)
    if old != prefix:
        print(f"  ! CLAUDE_CODE_SHELL_PREFIX is already {old!r}. Left alone, so commands get NO memory limit.")
    env.setdefault("CLAUDE_CODE_MAX_RETRIES", "15")
for ev in ("SessionStart", "SessionEnd", "Stop"):
    groups = hooks.setdefault(ev, [])
    if what == "add":
        if not any(h.get("command") == hook for g in groups for h in g.get("hooks", [])):
            groups.append({"hooks": [{"type": "command", "command": hook, "timeout": 5}]})
    else:
        for g in groups:
            g["hooks"] = [h for h in g.get("hooks", []) if h.get("command") != hook]
        hooks[ev] = [g for g in groups if g["hooks"]]
        if not hooks[ev]:
            del hooks[ev]
if what == "remove":
    if env.get("CLAUDE_CODE_SHELL_PREFIX") == prefix:
        del env["CLAUDE_CODE_SHELL_PREFIX"]
        if env.get("CLAUDE_CODE_MAX_RETRIES") == "15":
            del env["CLAUDE_CODE_MAX_RETRIES"]
for k in ("env", "hooks"):
    if not d[k]:
        del d[k]
if json.dumps(d) == before:
    print("  settings.json: nothing to change")
elif dry:
    print(f"  would edit: {path}")
else:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if text:
        b = f"{path}.bak-session-keeper-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, b)
        print(f"  backup: {b}")
    with open(path + ".new", "w") as f:
        f.write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    if text:
        shutil.copymode(path, path + ".new")
    os.replace(path + ".new", path)
    print(f"  {path}")
PY
}

# Any reload of the user manager, also the one that enable and disable do, makes systemd-oomd
# forget the login session until the system manager is reloaded too. So this comes last.
oomd_refresh() {
  if [[ $dry ]]; then say "  would run: sudo systemctl daemon-reload"
  elif ! sudo -n systemctl daemon-reload 2>/dev/null; then
    say "  ! Please also run: sudo systemctl daemon-reload"
  fi
}

[[ $EUID -ne 0 ]] || die "run this as your normal user, not as root."

if [[ $uninstall ]]; then
  say "Removing session-keeper"
  edit_settings remove # first, so that no session calls a file that is gone
  do_ systemctl --user disable --now session-keeper.service pc-cleanup.timer 2>/dev/null || true
  do_ systemctl --user disable tmux-server.service 2>/dev/null || true # not stopped: your sessions are in it
  # Open sessions keep the wrapper setting until they are closed, so leave one that just runs the command.
  if [[ -e $bin/claude-contain && ! $dry ]]; then
    printf '#!/bin/bash\n# left by session-keeper for sessions that were open; delete me once they are closed\nexec /bin/bash -c "$*"\n' >"$bin/claude-contain.new"
    chmod 755 "$bin/claude-contain.new" && mv "$bin/claude-contain.new" "$bin/claude-contain"
  fi
  do_ rm -f "$bin/session-keeper" "$bin/pc-cleanup" "$units"/{session-keeper.service,claude-work.slice,tmux-server.service,pc-cleanup.service,pc-cleanup.timer}
  for f in "$units"/*.d/session-keeper.conf; do
    [[ -e $f ]] || continue
    do_ rm -f "$f"; do_ rmdir --ignore-fail-on-non-empty "$(dirname "$f")"
  done
  do_ rm -rf "$skill" "$HOME/.local/state/session-keeper"
  do_ systemctl --user daemon-reload
  oomd_refresh
  say "Done. Left in place: $bin/claude-contain (harmless; delete it once all Claude sessions are closed)."
  ls /etc/sysctl.d/90-session-keeper.conf /etc/NetworkManager/conf.d/zz-session-keeper.conf \
    /etc/systemd/logind.conf.d/session-keeper.conf 2>/dev/null | sed 's/^/System setting still there, remove with: sudo rm /' || true
  exit
fi

# --- checks
[[ $(uname) == Linux ]] || die "this needs Linux with systemd."
for c in systemctl systemd-run tmux python3 claude; do command -v "$c" >/dev/null || die "'$c' is not installed."; done
v=$(systemctl --version | awk 'NR==1{print int($2)}')
((v >= 254)) || die "systemd 254 or newer is needed (Ubuntu 24.04, Fedora 39, Debian 13 or later). You have $v."
systemctl --user show-environment >/dev/null 2>&1 || die "your systemd user session is not reachable. Run this in a normal login."
[[ $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]] || die "cgroup v2 is needed."
[[ ! -s $settings ]] || python3 -I -c 'import json, sys; json.load(open(sys.argv[1]))' "$settings" 2>/dev/null ||
  die "$settings is not valid JSON. Fix that first; nothing was changed."

say "Installing session-keeper"
put 755 "$here/scripts/claude-contain" "$bin/claude-contain"
put 755 "$here/scripts/session-keeper" "$bin/session-keeper"
for f in session-keeper.service tmux-server.service; do put 644 "$here/systemd/user/$f" "$units/$f"; done
for f in "$here"/systemd/user/*.d/session-keeper.conf; do put 644 "$f" "$units/${f#"$here/systemd/user/"}"; done
if [[ -e $units/claude-work.slice ]]; then
  say "  kept your memory limits: $units/claude-work.slice"
else
  put 644 "$here/systemd/user/claude-work.slice" "$units/claude-work.slice"
fi
# as a plugin, Claude Code already has the skill
[[ $here == */.claude/plugins/* ]] || put 644 "$here/skills/session-keeper/SKILL.md" "$skill/SKILL.md"
if [[ $cleanup ]]; then
  put 755 "$here/scripts/pc-cleanup" "$bin/pc-cleanup"
  for f in pc-cleanup.service pc-cleanup.timer; do put 644 "$here/systemd/user/$f" "$units/$f"; done
fi

do_ systemctl --user daemon-reload
do_ systemctl --user enable session-keeper.service tmux-server.service
do_ systemctl --user restart session-keeper.service
[[ ! $cleanup ]] || do_ systemctl --user enable --now pc-cleanup.timer
do_ loginctl enable-linger || say "  ! Could not turn on linger: the keeper will stop when you log out."
oomd_refresh
edit_settings add # when everything it points to exists
do_ "$bin/session-keeper" seed

if [[ $system ]]; then
  say "System settings (sudo)"
  do_ sudo install -Dm644 "$here/system/sysctl.conf" /etc/sysctl.d/90-session-keeper.conf
  do_ sudo sysctl -q -p /etc/sysctl.d/90-session-keeper.conf
  if [[ -d /etc/NetworkManager/conf.d ]]; then
    do_ sudo install -m644 "$here/system/networkmanager.conf" /etc/NetworkManager/conf.d/zz-session-keeper.conf
    do_ sudo systemctl reload NetworkManager
  fi
  do_ sudo install -Dm644 "$here/system/logind.conf" /etc/systemd/logind.conf.d/session-keeper.conf
  if [[ $(</proc/swaps) == *zram* || -e /etc/systemd/zram-generator.conf ]]; then
    say "  compressed swap is already set up"
  elif command -v apt-get >/dev/null; then
    do_ sudo apt-get install -y systemd-zram-generator
    do_ sudo install -m644 "$here/system/zram-generator.conf" /etc/systemd/zram-generator.conf
  else
    say "  ! For compressed swap, install zram-generator and copy system/zram-generator.conf to /etc/systemd/"
  fi
  say "  These are fully active after the next restart."
fi

[[ ! $dry ]] || { say "Dry run: nothing was changed."; exit; }
say
say "Done. Restart Claude sessions that are open now, so that they get the memory limit."
say "See what is being watched:  session-keeper status"
[[ :$PATH: == *":$bin:"* ]] || say "($bin is not in your PATH; use $bin/session-keeper)"
