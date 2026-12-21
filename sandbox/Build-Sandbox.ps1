[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

function Invoke-RequiredCommand {
    param(
        [Parameter(Mandatory)] [string] $Executable,
        [Parameter(Mandatory)] [string[]] $Arguments
    )

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Executable $($Arguments -join ' ')"
    }
}

Push-Location $repoRoot
try {
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $python311Exe = py -0p |
            Where-Object { $_ -match '3\.11' } |
            ForEach-Object { ($_ -split '\s+')[-1] } |
            Select-Object -First 1
        if (-not $python311Exe -or -not (Test-Path -LiteralPath $python311Exe)) {
            throw "Python 3.11 was not found. Run 'py -0p' and install a CPython 3.11 runtime."
        }
        Invoke-RequiredCommand -Executable $python311Exe -Arguments @("-m", "venv", ".venv")
    }

    $pythonVersion = & $venvPython --version
    if ($pythonVersion -notmatch "Python 3\.11") {
        throw "The sandbox .venv must use Python 3.11; found: $pythonVersion"
    }

    Invoke-RequiredCommand -Executable $venvPython -Arguments @("-m", "pip", "install", "-r", "requirements-dev.lock")
    Invoke-RequiredCommand -Executable $venvPython -Arguments @("-m", "pip", "install", "-r", "requirements-windows.lock")
    Invoke-RequiredCommand -Executable $venvPython -Arguments @(
        "-m", "pip", "install", "-e", ".", "--no-deps", "--no-build-isolation"
    )

    Write-Host "Sandbox environment and editable package build are ready. No tests or game were run."
}
finally {
    Pop-Location
}
