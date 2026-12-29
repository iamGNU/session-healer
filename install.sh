#!/bin/bash
# session-healer installer for Linux and macOS. Run it as your normal user, not with sudo.
# On Windows use install.ps1.
#
#   ./install.sh                 install, or update an existing install
#   ./install.sh --cleanup       Linux: also clean caches and temporary files once a week
#   ./install.sh --system        Linux: also change system settings (uses sudo): compressed swap,
#                                Wi-Fi stays awake, closing the lid while charging does not suspend
#   ./install.sh --uninstall     remove everything this script installed
#   ./install.sh --dry-run ...   only show what would happen
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
bin=$HOME/.local/bin units=$HOME/.config/systemd/user skill=$HOME/.claude/skills/session-healer
settings=$HOME/.claude/settings.json
agent=com.github.iamgnu.session-healer plist=$HOME/Library/LaunchAgents/com.github.iamgnu.session-healer.plist
mac=''; [[ $(uname) != Darwin ]] || mac=1
dry='' cleanup='' system='' uninstall=''

for a in "$@"; do
  case $a in
    --cleanup) cleanup=1 ;;
    --system) system=1 ;;
    --uninstall) uninstall=1 ;;
    --dry-run) dry=1 ;;
    -h | --help) sed -n '2,12s/^# \{0,1\}//p' "$0"; exit ;;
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

# It was called session-keeper until 29 December 2026. Take over what that left, or two watchers would run.
from_old_name() {
  local f
  [[ -e $bin/session-keeper && ! -L $bin/session-keeper ]] || return 0
  say "  taking over from session-keeper, the old name"
  if [[ $mac ]]; then
    do_ launchctl bootout "gui/$UID/com.github.iamgnu.session-keeper" 2>/dev/null || true
    do_ rm -f "$HOME/Library/LaunchAgents/com.github.iamgnu.session-keeper.plist"
  else
    do_ systemctl --user disable --now session-keeper.service 2>/dev/null || true
    do_ rm -f "$units/session-keeper.service" "$units"/*.d/session-keeper.conf
  fi
  for f in "$HOME/.local/state" "$HOME/.config"; do
    [[ ! -d $f/session-keeper || -e $f/session-healer ]] || do_ mv "$f/session-keeper" "$f/session-healer"
  done
  do_ rm -rf "$HOME/.claude/skills/session-keeper"
  do_ ln -sfn session-healer "$bin/session-keeper" # open sessions still call the old name
}

# The healer itself edits Claude Code's settings.json, so that this works the same everywhere.
edit_settings() { "$python" -I "$here/scripts/session-healer" settings "$1" ${dry:+--dry-run}; }

# Any reload of the user manager, also the one that enable and disable do, makes systemd-oomd
# forget the login session until the system manager is reloaded too. So this comes last.
oomd_refresh() {
  if [[ $dry ]]; then say "  would run: sudo systemctl daemon-reload"
  elif ! sudo -n systemctl daemon-reload 2>/dev/null; then
    say "  ! Please also run: sudo systemctl daemon-reload"
  fi
}

[[ $EUID -ne 0 ]] || die "run this as your normal user, not as root."
python=$(command -v python3) || die "'python3' is not installed."
[[ ! $mac || ! $cleanup$system ]] || die "--cleanup and --system are only for Linux."
if [[ $mac ]]; then
  # Without Apple's command line tools, /usr/bin/python3 only offers to install them.
  "$python" -c '' 2>/dev/null || die "python3 does not run. Install it with: xcode-select --install"
fi

if [[ $mac && $uninstall ]]; then
  say "Removing session-healer"
  edit_settings remove
  do_ launchctl bootout "gui/$UID/$agent" 2>/dev/null || true
  do_ rm -f "$plist" "$bin/session-healer" "$bin/session-keeper"
  do_ rm -rf "$skill" "$HOME/.local/state/session-healer"
  say "Done."
  exit
fi

if [[ $mac ]]; then
  for c in tmux claude; do command -v "$c" >/dev/null || die "'$c' is not installed.$([[ $c != tmux ]] || echo ' Install it with: brew install tmux')"; done
  say "Installing session-healer"
  from_old_name
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  # with the python3 that was found here, as macOS has no fixed place for it
  { echo "#!$python -I"; tail -n +2 "$here/scripts/session-healer"; } >"$tmp/session-healer"
  put 755 "$tmp/session-healer" "$bin/session-healer"
  [[ $here == */.claude/plugins/* ]] || put 644 "$here/skills/session-healer/SKILL.md" "$skill/SKILL.md"
  log=$HOME/Library/Logs/session-healer.log
  path=$(dirname "$(command -v tmux)"):$(dirname "$(command -v claude)"):/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
  "$python" -I - "$agent" "$bin/session-healer" "$path" "$log" >"$tmp/plist" <<'PY'
import plistlib, sys
label, healer, path, log = sys.argv[1:]
sys.stdout.write(plistlib.dumps(dict(
    Label=label, ProgramArguments=[healer, "run"], RunAtLoad=True, KeepAlive=True, ThrottleInterval=10, ProcessType="Background",
    EnvironmentVariables=dict(PATH=path, LANG="en_US.UTF-8"), StandardOutPath=log, StandardErrorPath=log)).decode())
PY
  put 644 "$tmp/plist" "$plist"
  edit_settings add
  do_ launchctl bootout "gui/$UID/$agent" 2>/dev/null || true
  # right after a bootout the old one may still be on its way out
  for i in 1 2 3 4 5; do do_ launchctl bootstrap "gui/$UID" "$plist" && break; [[ $i != 5 ]] || die "macOS did not start the watcher."; sleep 1; done
  do_ "$bin/session-healer" seed
  [[ ! $dry ]] || { say "Dry run: nothing was changed."; exit; }
  say
  say "Done. See what is being watched:  session-healer status"
  [[ :$PATH: == *":$bin:"* ]] || say "($bin is not in your PATH; use $bin/session-healer)"
  exit
fi

if [[ $uninstall ]]; then
  say "Removing session-healer"
  edit_settings remove # first, so that no session calls a file that is gone
  for u in session-healer.service pc-cleanup.timer; do # one by one: one that is missing would stop the other
    do_ systemctl --user disable --now "$u" 2>/dev/null || true
  done
  do_ systemctl --user disable tmux-server.service 2>/dev/null || true # not stopped: your sessions are in it
  # Open sessions keep the wrapper setting until they are closed, so leave one that just runs the command.
  if [[ -e $bin/claude-contain && ! $dry ]]; then
    printf '#!/bin/bash\n# left by session-healer for sessions that were open; delete me once they are closed\nexec /bin/bash -c "$*"\n' >"$bin/claude-contain.new"
    chmod 755 "$bin/claude-contain.new" && mv "$bin/claude-contain.new" "$bin/claude-contain"
  fi
  do_ rm -f "$bin/session-healer" "$bin/session-keeper" "$bin/pc-cleanup" "$units"/{session-healer.service,claude-work.slice,tmux-server.service,pc-cleanup.service,pc-cleanup.timer}
  for f in "$units"/*.d/session-healer.conf; do
    [[ -e $f ]] || continue
    do_ rm -f "$f"; do_ rmdir --ignore-fail-on-non-empty "$(dirname "$f")"
  done
  do_ rm -rf "$skill" "$HOME/.local/state/session-healer"
  do_ systemctl --user daemon-reload
  oomd_refresh
  say "Done. Left in place: $bin/claude-contain (harmless; delete it once all Claude sessions are closed)."
  ls /etc/sysctl.d/90-session-healer.conf /etc/NetworkManager/conf.d/zz-session-healer.conf \
    /etc/systemd/logind.conf.d/session-healer.conf 2>/dev/null | sed 's/^/System setting still there, remove with: sudo rm /' || true
  exit
fi

# --- checks
[[ $(uname) == Linux ]] || die "this script is for Linux and macOS. On Windows use install.ps1."
for c in systemctl systemd-run tmux python3 claude; do command -v "$c" >/dev/null || die "'$c' is not installed."; done
v=$(systemctl --version | awk 'NR==1{print int($2)}')
((v >= 254)) || die "systemd 254 or newer is needed (Ubuntu 24.04, Fedora 39, Debian 13 or later). You have $v."
systemctl --user show-environment >/dev/null 2>&1 || die "your systemd user session is not reachable. Run this in a normal login."
[[ $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]] || die "cgroup v2 is needed."
[[ ! -s $settings ]] || python3 -I -c 'import json, sys; json.load(open(sys.argv[1]))' "$settings" 2>/dev/null ||
  die "$settings is not valid JSON. Fix that first; nothing was changed."

say "Installing session-healer"
from_old_name
put 755 "$here/scripts/claude-contain" "$bin/claude-contain"
put 755 "$here/scripts/session-healer" "$bin/session-healer"
for f in session-healer.service tmux-server.service; do put 644 "$here/systemd/user/$f" "$units/$f"; done
for f in "$here"/systemd/user/*.d/session-healer.conf; do put 644 "$f" "$units/${f#"$here/systemd/user/"}"; done
if [[ -e $units/claude-work.slice ]]; then
  say "  kept your memory limits: $units/claude-work.slice"
else
  put 644 "$here/systemd/user/claude-work.slice" "$units/claude-work.slice"
fi
# as a plugin, Claude Code already has the skill
[[ $here == */.claude/plugins/* ]] || put 644 "$here/skills/session-healer/SKILL.md" "$skill/SKILL.md"
if [[ $cleanup ]]; then
  put 755 "$here/scripts/pc-cleanup" "$bin/pc-cleanup"
  for f in pc-cleanup.service pc-cleanup.timer; do put 644 "$here/systemd/user/$f" "$units/$f"; done
fi

do_ systemctl --user daemon-reload
do_ systemctl --user enable session-healer.service tmux-server.service
do_ systemctl --user restart session-healer.service
[[ ! $cleanup ]] || do_ systemctl --user enable --now pc-cleanup.timer
[[ $(loginctl show-user "$USER" -p Linger 2>/dev/null) == Linger=yes ]] || do_ loginctl enable-linger || say "  ! Could not turn on linger: the healer will stop when you log out."
oomd_refresh
edit_settings add # when everything it points to exists
do_ "$bin/session-healer" seed

if [[ $system ]]; then
  say "System settings (sudo)"
  do_ sudo rm -f /etc/sysctl.d/90-session-keeper.conf /etc/NetworkManager/conf.d/zz-session-keeper.conf /etc/systemd/logind.conf.d/session-keeper.conf # old name
  do_ sudo install -Dm644 "$here/system/sysctl.conf" /etc/sysctl.d/90-session-healer.conf
  do_ sudo sysctl -q -p /etc/sysctl.d/90-session-healer.conf
  if [[ -d /etc/NetworkManager/conf.d ]]; then
    do_ sudo install -m644 "$here/system/networkmanager.conf" /etc/NetworkManager/conf.d/zz-session-healer.conf
    do_ sudo systemctl reload NetworkManager
  fi
  do_ sudo install -Dm644 "$here/system/logind.conf" /etc/systemd/logind.conf.d/session-healer.conf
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
say "See what is being watched:  session-healer status"
[[ :$PATH: == *":$bin:"* ]] || say "($bin is not in your PATH; use $bin/session-healer)"
