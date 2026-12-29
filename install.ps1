# session-healer installer for Windows. No administrator rights needed.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1               install, or update
#   powershell -ExecutionPolicy Bypass -File install.ps1 -DryRun       only show what would happen
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall    remove everything again
param([switch]$Uninstall, [switch]$DryRun)
$ErrorActionPreference = 'Stop'

$bin = Join-Path $env:USERPROFILE '.local\bin'
$healer = Join-Path $bin 'session-healer.py'
$command = Join-Path $bin 'session-healer.cmd'
$skill = Join-Path $env:USERPROFILE '.claude\skills\session-healer'
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$here = $PSScriptRoot

function Stop-Here($text) { Write-Host "Stopped: $text" -ForegroundColor Red; exit 1 }
function Step($text, [scriptblock]$do) { if ($DryRun) { Write-Host "  would $text" } else { & $do; Write-Host "  $text" } }

# The Python that Windows offers from the Store is only a link to the Store until it is installed, so try it.
function Find-Python {
    foreach ($try in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $try[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($try | Select-Object -Skip 1) + @('-I', '-c', 'import sys; print(sys.executable if sys.version_info >= (3, 8) else str())')
        $found = try { & $try[0] @rest 2>$null } catch { $null }
        if ($found -and (Test-Path $found)) { return $found }
    }
}

$python = Find-Python
if (-not $python) { Stop-Here "Python 3.8 or newer is needed. Install it with:  winget install Python.Python.3.13  and open a new terminal." }
# Every call to the healer goes through this. Its own exit code decides, not what it prints.
function Healer($file) {
    & $python -I -X utf8 $file @args
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

if ($Uninstall) {
    Write-Host 'Removing session-healer'
    $source = Join-Path $here 'scripts\session-healer'
    if ($DryRun) { Healer $source settings remove --dry-run } else { Healer $source settings remove }
    Step 'stop the watcher' { Healer $source stop }
    Step 'remove it from the programs that start at login' { Remove-ItemProperty $run 'session-healer' -ErrorAction SilentlyContinue }
    foreach ($f in $healer, $command, (Join-Path $bin 'session-keeper.py'), $skill, (Join-Path $env:USERPROFILE '.local\state\session-healer')) {
        if (Test-Path $f) { Step "remove $f" { Remove-Item -LiteralPath $f -Recurse -Force } }
    }
    exit
}

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { Stop-Here "'claude' is not installed or not in your PATH." }

Write-Host 'Installing session-healer'
# It was called session-keeper until 29 December 2026. Take over what that left, or two watchers would run.
$old = Join-Path $bin 'session-keeper.py'
if ((Test-Path $old) -and -not (Select-String -Quiet -SimpleMatch 'session-healer.py' $old)) {
    Step 'take over from session-keeper, the old name' {
        Healer $old stop
        Remove-ItemProperty $run 'session-keeper' -ErrorAction SilentlyContinue
        foreach ($d in '.local\state', '.config') {
            $from = Join-Path $env:USERPROFILE "$d\session-keeper"; $to = Join-Path $env:USERPROFILE "$d\session-healer"
            if ((Test-Path $from) -and -not (Test-Path $to)) { Move-Item -LiteralPath $from $to }
        }
        foreach ($f in (Join-Path $bin 'session-keeper.cmd'), (Join-Path $env:USERPROFILE '.claude\skills\session-keeper')) {
            if (Test-Path $f) { Remove-Item -LiteralPath $f -Recurse -Force }
        }
        # open sessions still call the old name
        Set-Content $old "import os, runpy`nrunpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'session-healer.py'), run_name='__main__')" -Encoding Ascii
    }
}
Step "write $healer" {
    New-Item -ItemType Directory -Force $bin | Out-Null
    if (Test-Path $healer) { Healer $healer stop }
    Copy-Item (Join-Path $here 'scripts\session-healer') $healer -Force
}
Step "write $command" { Set-Content $command "@`"$python`" -I -X utf8 `"%~dp0session-healer.py`" %*" -Encoding Default }
# as a plugin, Claude Code already has the skill
if ($here -notlike '*\.claude\plugins\*') {
    Step "write $skill\SKILL.md" {
        New-Item -ItemType Directory -Force $skill | Out-Null
        Copy-Item (Join-Path $here 'skills\session-healer\SKILL.md') $skill -Force
    }
}
if ($DryRun) { Healer (Join-Path $here 'scripts\session-healer') settings add --dry-run } else { Healer $healer settings add }
Step 'start the watcher at login' {
    $pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
    if (-not (Test-Path $run)) { New-Item $run | Out-Null }      # missing in a new user account
    Set-ItemProperty $run 'session-healer' "`"$pythonw`" -I -X utf8 `"$healer`" run"
}
Step 'start the watcher now' { Healer $healer start }
Step 'watch the sessions that are open' { Healer $healer seed }

if ($DryRun) { Write-Host 'Dry run: nothing was changed.'; exit }
Write-Host ''
Write-Host 'Done. See what is being watched:  session-healer status'
if (($env:PATH -split ';') -notcontains $bin) { Write-Host "($bin is not in your PATH; use $command)" }
