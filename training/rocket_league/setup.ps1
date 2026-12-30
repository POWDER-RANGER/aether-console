# Sets up bot training on Windows. Everything goes in .venv inside this folder.
#   powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Step($text) { Write-Host "`n$text" -ForegroundColor Cyan }
function Run { & $args[0] $args[1..($args.Length - 1)]; if ($LASTEXITCODE) { throw "Failed: $args" } }

Step '[1/4] Python 3.12 environment in .venv'
& py -V:3.12 --version 2>$null
if ($LASTEXITCODE) {
    throw 'Python 3.12 is not installed. With the Python install manager: py install 3.12. It sits beside your other versions.'
}
if (-not (Test-Path .venv)) { Run py -V:3.12 -m venv .venv }
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

Step '[2/4] PyTorch for the NVIDIA card (the big download)'
Run $python -m pip install -r requirements-torch.txt --index-url https://download.pytorch.org/whl/cu126

Step '[3/4] Simulator, RLGym and RLBot''s Python side'
Run $python -m pip install -r requirements.txt

Step '[4/4] Check'
Run $python -m rltrain doctor
Run $python -m pytest -q -p no:cacheprovider tests
Write-Host "`nReady." -ForegroundColor Green
