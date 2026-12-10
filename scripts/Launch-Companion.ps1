param()
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:LOCALAPPDATA 'AetherGameCompanion'
$workbench = if ($env:AETHER_WORKBENCH) { $env:AETHER_WORKBENCH } else { Split-Path -Parent $PSScriptRoot }
$python = if ($env:AETHER_PYTHON) { $env:AETHER_PYTHON } else { Join-Path $workbench '.venv\Scripts\python.exe' }
$entry = Join-Path $workbench 'scripts\ranger_console.py'
$logDir = Join-Path $base 'launcher-logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$events = Join-Path $logDir 'launch.log'
function Record([string]$message) {
    Add-Content -LiteralPath $events -Encoding UTF8 -Value ('{0:o} {1}' -f [DateTimeOffset]::Now, $message)
}
$lock = New-Object System.Threading.Mutex($false, 'Local\AetherGameCompanionLauncher')
$locked = $false
try {
    try { $locked = $lock.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { Record 'Launch request already in progress'; exit 0 }
    foreach($file in @($python, $entry, (Join-Path $workbench 'src\aether\__init__.py'))) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing required file: $file" }
    }
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" |
        Where-Object { $_.SessionId -eq (Get-Process -Id $PID).SessionId -and $_.CommandLine -and
            $_.CommandLine.IndexOf($entry, [StringComparison]::OrdinalIgnoreCase) -ge 0 }
    if ($running) { Record 'Companion already running; no duplicate started'; exit 0 }
    $src = Join-Path $workbench 'src'
    $env:PYTHONPATH = if ($env:PYTHONPATH) { "$src;$env:PYTHONPATH" } else { $src }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $stdout = Join-Path $logDir "$stamp.stdout.log"
    $stderr = Join-Path $logDir "$stamp.stderr.log"
    $p = Start-Process -FilePath $python -ArgumentList ('"{0}"' -f $entry) -WorkingDirectory $workbench -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    if ($p.WaitForExit(1800)) { throw "Companion exited during startup ($($p.ExitCode)); see $stderr" }
    Record "Started PID $($p.Id); see $stderr for startup errors"
} catch {
    Record "FAILED: $($_.Exception.Message)"
    Write-Error $_
    exit 1
} finally {
    if ($locked) { $lock.ReleaseMutex() }
    $lock.Dispose()
}
