<#
.SYNOPSIS
  Read-only readiness check for the pinned standalone MGS1 test game. Does not grant bot control.
.EXAMPLE
  .\scripts\Start-AetherStable.ps1
.EXAMPLE
  .\scripts\Start-AetherStable.ps1 -StartGame -WaitSeconds 20
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$StartGame,
    [ValidateSet('AetherWindowed','GogStock')][string]$Profile = 'AetherWindowed',
    [ValidateRange(1, 60)][int]$WaitSeconds = 12
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'This standalone MGS launcher requires Windows.' }
if ($Profile -eq 'GogStock') { $game = Join-Path $env:ProgramFiles 'GOG Galaxy\Games\Metal Gear Solid\mgsi.exe' }
else { $game = Join-Path $HOME 'Aether\mgs-story-windowed\mgsi.exe' }
$python = Join-Path $HOME 'Aether\aether-platform\.venv\Scripts\python.exe'
$probe = Join-Path $PSScriptRoot 'stable-launch-probe.py'
$expectedHash = '795F92C157D820FCA62740F2144B45DD14A77D480585B60E3FEC53475064F23E'
$mutex = [Threading.Mutex]::new($false, 'Local\Aether.MGS1.StandaloneLaunch')
$owned = $false
$started = $null
$result = [ordered]@{
    schema = 'aether.stable-launch.v1'
    timestamp_utc = [DateTime]::UtcNow.ToString('o')
    mode = if ($StartGame) { 'start' } else { 'preflight' }
    build = 'mgs1-gog-2000'
    profile = $Profile
    status = 'UNEXPECTED_ERROR'
    detail = $null
    started_pid = $null
    window = $null
}

function Finish([string]$status, [string]$detail) {
    $result.status = $status
    $result.detail = $detail
}

try {
    if (-not (Test-Path -LiteralPath $game -PathType Leaf)) {
        Finish 'GAME_NOT_INSTALLED' 'The exact pinned standalone game executable is missing.'
    } elseif ((Get-FileHash -LiteralPath $game -Algorithm SHA256).Hash -ne $expectedHash) {
        Finish 'BUILD_MISMATCH' 'The standalone executable SHA256 differs from the tested build; no launch attempted.'
    } elseif (-not (Test-Path -LiteralPath $python -PathType Leaf) -or -not (Test-Path -LiteralPath $probe -PathType Leaf)) {
        Finish 'PROBE_UNAVAILABLE' 'The Aether Python environment or readiness probe is missing.'
    } else {
        try { $owned = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $owned = $true }
        if (-not $owned) {
            Finish 'LAUNCH_BUSY' 'A standalone readiness check or launch is already active.'
        } else {
            $running = @(Get-Process -Name 'mgsi' -ErrorAction SilentlyContinue)
            $session = (Get-Process -Id $PID).SessionId
            $foreign = @($running | Where-Object { $_.Path -ne $game -or $_.SessionId -ne $session })
            if ($foreign.Count -gt 0 -or $running.Count -gt 1) {
                Finish 'EXISTING_GAME_CONFLICT' 'An alternate or unverifiable MGS process exists. No duplicate started.'
            } elseif ($running.Count -eq 0 -and -not $StartGame) {
                Finish 'READY_TO_LAUNCH' 'Pinned executable and probe found. No game was started in preflight mode.'
            } elseif ($running.Count -eq 0 -and -not $PSCmdlet.ShouldProcess($game, 'Start standalone MGS1')) {
                Finish 'READY_TO_LAUNCH' 'Launch was not requested through ShouldProcess.'
            } else {
                if ($running.Count -eq 0) {
                    $started = Start-Process -FilePath $game -WorkingDirectory (Split-Path -Parent $game) -WindowStyle Normal -PassThru
                    $result.started_pid = $started.Id
                    $gamePid = $started.Id
                    $seconds = $WaitSeconds
                } else {
                    $gamePid = $running[0].Id
                    $seconds = if ($StartGame) { $WaitSeconds } else { 1 }
                }
                # Exit status is based on checked metadata and pixels, not Start-Process success.
                $probeOutput = & $python $probe $gamePid $seconds $Profile
                if ($LASTEXITCODE -ne 0 -or -not $probeOutput) { throw 'The read-only window probe failed.' }
                $observed = ($probeOutput -join "`n") | ConvertFrom-Json
                Finish $observed.status $observed.detail
                $result.window = $observed.window
            }
        }
    }
} catch {
    Finish 'PREFLIGHT_ERROR' $_.Exception.Message
} finally {
    if ($owned) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
    if ($started) { $started.Dispose() }  # Dispose the handle, not the game process.
}

$logDir = Join-Path $env:LOCALAPPDATA 'Aether\logs'
try {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $result | ConvertTo-Json -Depth 6 -Compress | Add-Content -LiteralPath (Join-Path $logDir 'stable-launch.jsonl') -Encoding UTF8
} catch {
    Write-Warning 'Could not write the local readiness log.'
}
$result | ConvertTo-Json -Depth 6
if ($result.status -notin @('READY_TO_LAUNCH', 'WINDOW_READY', 'STOCK_VIDEO_READY')) { exit 2 }
exit 0
