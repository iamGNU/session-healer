# session-keeper installer for Windows. No administrator rights needed.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1               install, or update
#   powershell -ExecutionPolicy Bypass -File install.ps1 -DryRun       only show what would happen
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall    remove everything again
param([switch]$Uninstall, [switch]$DryRun)
$ErrorActionPreference = 'Stop'

$bin = Join-Path $env:USERPROFILE '.local\bin'
$keeper = Join-Path $bin 'session-keeper.py'
$command = Join-Path $bin 'session-keeper.cmd'
$skill = Join-Path $env:USERPROFILE '.claude\skills\session-keeper'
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
# Every call to the keeper goes through this. Its own exit code decides, not what it prints.
function Keeper($file) {
    & $python -I -X utf8 $file @args
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

if ($Uninstall) {
    Write-Host 'Removing session-keeper'
    $source = Join-Path $here 'scripts\session-keeper'
    if ($DryRun) { Keeper $source settings remove --dry-run } else { Keeper $source settings remove }
    Step 'stop the watcher' { Keeper $source stop }
    Step 'remove it from the programs that start at login' { Remove-ItemProperty $run 'session-keeper' -ErrorAction SilentlyContinue }
    foreach ($f in $keeper, $command, $skill, (Join-Path $env:USERPROFILE '.local\state\session-keeper')) {
        if (Test-Path $f) { Step "remove $f" { Remove-Item -LiteralPath $f -Recurse -Force } }
    }
    exit
}

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { Stop-Here "'claude' is not installed or not in your PATH." }

Write-Host 'Installing session-keeper'
Step "write $keeper" {
    New-Item -ItemType Directory -Force $bin | Out-Null
    if (Test-Path $keeper) { Keeper $keeper stop }
    Copy-Item (Join-Path $here 'scripts\session-keeper') $keeper -Force
}
Step "write $command" { Set-Content $command "@`"$python`" -I -X utf8 `"%~dp0session-keeper.py`" %*" -Encoding Default }
# as a plugin, Claude Code already has the skill
if ($here -notlike '*\.claude\plugins\*') {
    Step "write $skill\SKILL.md" {
        New-Item -ItemType Directory -Force $skill | Out-Null
        Copy-Item (Join-Path $here 'skills\session-keeper\SKILL.md') $skill -Force
    }
}
if ($DryRun) { Keeper (Join-Path $here 'scripts\session-keeper') settings add --dry-run } else { Keeper $keeper settings add }
Step 'start the watcher at login' {
    $pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
    if (-not (Test-Path $run)) { New-Item $run | Out-Null }      # missing in a new user account
    Set-ItemProperty $run 'session-keeper' "`"$pythonw`" -I -X utf8 `"$keeper`" run"
}
Step 'start the watcher now' { Keeper $keeper start }
Step 'watch the sessions that are open' { Keeper $keeper seed }

if ($DryRun) { Write-Host 'Dry run: nothing was changed.'; exit }
Write-Host ''
Write-Host 'Done. See what is being watched:  session-keeper status'
if (($env:PATH -split ';') -notcontains $bin) { Write-Host "($bin is not in your PATH; use $command)" }
