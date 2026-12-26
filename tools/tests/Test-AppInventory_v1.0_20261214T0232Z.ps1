# Offline tests for Get-AppInventory pure helpers and C# parsers. Runs on any OS with PowerShell 7.
param([string]$ScriptPath = (Join-Path $PSScriptRoot '../Get-AppInventory_v1.0_20261214T0232Z.ps1'))
$ErrorActionPreference = 'Stop'
$env:APPINV_NO_MAIN = '1'
. $ScriptPath
$script:Warnings = New-Object System.Collections.Generic.List[string]
$pass = 0; $fail = 0
function Check([string]$name, $actual, $expected) {
    $ok = if ($expected -is [array]) { (@($actual) -join '|') -eq (@($expected) -join '|') } else { $actual -eq $expected }
    if ($ok) { $script:pass++ } else { $script:fail++; Write-Host "FAIL $name`n  expected: $expected`n  actual:   $actual" -ForegroundColor Red }
}

# ROT13
Check 'rot13' (ConvertFrom-Rot13 'Zvpebfbsg.JvaqbjfGrezvany_8jrxlo3q8oojr!Ncc') 'Microsoft.WindowsTerminal_8wekyb3d8bbwe!App'
Check 'rot13 guid' (ConvertFrom-Rot13 '{6Q809377-6NS0-444O-8957-N3773S02200R}\Zbmvyyn\nccf.rkr') '{6D809377-6AF0-444B-8957-A3773F02200E}\Mozilla\apps.exe'

# Known folders
Check 'knownfolder' (Resolve-KnownFolderPath '{6D809377-6AF0-444B-8957-A3773F02200E}\Git\git-bash.exe' @{ ProgramFilesX64 = 'C:\Program Files' }) 'C:\Program Files\Git\git-bash.exe'
Check 'knownfolder unknown' (Resolve-KnownFolderPath 'C:\x\y.exe' @{}) 'C:\x\y.exe'

# Command lines
Check 'exe quoted' (Get-ExeFromCommand '"C:\Program Files\Docker\Docker\Docker Desktop.exe" -Autostart') 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
Check 'exe unquoted space' (Get-ExeFromCommand 'C:\Program Files\Tailscale\tailscaled.exe --flag x') 'C:\Program Files\Tailscale\tailscaled.exe'
Check 'exe rundll' (Get-ExeFromCommand 'C:\Windows\System32\rundll32.exe C:\x\y.dll,Entry') 'C:\Windows\System32\rundll32.exe'
Check 'exe dev prefix' (Get-ExeFromCommand '\??\C:\Program Files\Oracle\VirtualBox\drivers\vboxsup\VBoxSup.sys') 'C:\Program Files\Oracle\VirtualBox\drivers\vboxsup\VBoxSup.sys'
Check 'exe null' (Get-ExeFromCommand '') $null

# Paths
$a = Get-TailPath 'C:\Program Files\Git\'
Check 'tail drive' $a '\program files\git'
Check 'tail device' (Get-TailPath '\Device\HarddiskVolume3\Program Files\Git\cmd\git.exe') '\program files\git\cmd\git.exe'
Check 'tail volume' (Get-TailPath '\VOLUME{01d9a1b2c3d4e5f6-12345678}\PROGRAM FILES\GIT\CMD\GIT.EXE') '\program files\git\cmd\git.exe'
$gt = @('\program files', '\program files (x86)', '\users\user1\appdata\local')
Check 'generic pf' (Test-GenericDir 'c:\program files' $gt) $true
Check 'generic windows' (Test-GenericDir 'c:\windows\system32' $gt) $true
Check 'generic pkgcache' (Test-GenericDir 'c:\programdata\package cache\{abc}' $gt) $true
Check 'not generic' (Test-GenericDir 'c:\program files\git' $gt) $false
Check 'not generic python' (Test-GenericDir 'c:\python314' $gt) $false

# Background exe classification
Check 'bg unins' (Test-BackgroundExe 'unins000.exe') $true
Check 'bg update' (Test-BackgroundExe 'githubdesktopupdate.exe') $true
Check 'bg crashpad' (Test-BackgroundExe 'crashpad_handler.exe') $true
Check 'fg discord' (Test-BackgroundExe 'discord.exe') $false
Check 'fg docker' (Test-BackgroundExe 'docker desktop.exe') $false

# Publisher token
Check 'pub nvidia' (Get-PublisherToken 'NVIDIA Corporation') 'nvidia'
Check 'pub intel' (Get-PublisherToken 'Intel(R) Corporation') 'intel'
Check 'pub store hash' (Get-PublisherToken 'CN=A225F3B5-240D-4EE9-BCF4-697A07F5E93E') $null
Check 'pub nefarius' (Get-PublisherToken 'Nefarius Software Solutions e.U.') 'nefarius'

# winget table (5 columns, truncation, spinner residue, footer)
$wg = @(
    "   - `r   \ `r                                                                  ",
    'Name                                   Id                                  Version          Available        Source',
    '-------------------------------------------------------------------------------------------------------------------',
    'Git                                    Git.Git                             2.56.1.2         2.57.0           winget',
    'NVIDIA Graphics Driver 621.14          ARP\Machine\X64\{B2FE1952-0186-46C… 621.14',
    'Microsoft Visual C++ v14 Redistribut…  Microsoft.VCRedist.2015+.x64        14.51.36247.0                     winget',
    'Claude                                 MSIX\Claude_1.2.3.0_x64__pzs8sxrjxfjjc 1.2.3.0',
    '3 upgrades available.'
)
$rows = @(ConvertFrom-WingetTable $wg)
Check 'wg count' $rows.Count 4
Check 'wg git avail' $rows[0].Available '2.57.0'
Check 'wg git source' $rows[0].Source 'winget'
Check 'wg arp id' $rows[1].Id 'ARP\Machine\X64\{B2FE1952-0186-46C…'
Check 'wg arp trunc' $rows[1].Truncated $true
Check 'wg vc avail empty' $rows[2].Available ''
Check 'wg vc version' $rows[2].Version '14.51.36247.0'
# 4-column (no Available) layout
$wg4 = @('Name    Id         Version  Source', '------------------------------------', 'fd      sharkdp.fd 10.5.2   winget')
$r4 = @(ConvertFrom-WingetTable $wg4)
Check 'wg4 source' $r4[0].Source 'winget'
Check 'wg4 avail' $r4[0].Available ''
Check 'wg empty' @(ConvertFrom-WingetTable @('No installed package found matching input criteria.')).Count 0

# Usage bands
$now = Get-Date '2026-12-14T12:00'
Check 'band running' (Get-UsageBand $null $true $now) 'running-now'
Check 'band none' (Get-UsageBand $null $false $now) 'no-evidence'
Check 'band 7' (Get-UsageBand ($now.AddDays(-3)) $false $now) 'used-7d'
Check 'band 90' (Get-UsageBand ($now.AddDays(-60)) $false $now) 'used-90d'
Check 'band old' (Get-UsageBand ($now.AddDays(-400)) $false $now) 'older-than-365d'

# Runtime classification against names from the MSI's installed list
$expectProtected = @{
    'Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161' = 'VC++ runtime'
    'Microsoft Windows Desktop Runtime - 9.0.8 (x64)'               = '.NET runtime'
    'Microsoft .NET Core Runtime - 3.1.32 (x64)'                    = '.NET runtime'
    'Microsoft.Win32WebViewHost'                                    = 'WebView2'
    'Nefarius Virtual Gamepad Emulation Bus Driver'                 = 'virtual gamepad driver (Nefarius ViGEm)'
    'Python 3.14.6 (64-bit)'                                        = 'Python runtime'
    'Docker Desktop'                                                = 'Docker'
    'Oracle VirtualBox 7.2.16'                                      = 'VirtualBox'
    'Ollama version 0.40.16'                                        = 'Ollama'
    'Tailscale'                                                     = 'Tailscale'
    'NVIDIA Graphics Driver 621.14'                                 = 'NVIDIA driver/GPU runtime'
    'NVIDIA CUDA Toolkit 13.5'                                      = 'NVIDIA driver/GPU runtime'
    'Intel(R) Chipset Device Software'                              = 'hardware driver'
    'Realtek Audio Driver'                                          = 'hardware driver'
    'MicrosoftCorporationII.WinAppRuntime.Main.1.8'                 = 'Windows App SDK runtime'
    'Microsoft GameInput'                                           = 'gaming/DirectX runtime'
}
foreach ($k in $expectProtected.Keys) { Check "runtime $k" (Get-RuntimeReason $k) $expectProtected[$k] }
foreach ($n in 'Discord', 'Steam', 'Lively Wallpaper version 2.2.1.0', 'FACEBOOK.FACEBOOK', 'Grammarly for Windows', 'Microsoft.MicrosoftSolitaireCollection') {
    Check "not runtime $n" (Get-RuntimeReason $n) $null
}

# VC++ import -> redist name
$vc14x64 = 'Microsoft Visual C++ v14 Redistributable (x64) - 14.51.36247'
$vc14x86 = 'Microsoft Visual C++ v14 Redistributable (x86) - 14.51.36247'
$vc08 = 'Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161'
Check 'redist 14 x64' ($vc14x64 -match (Get-RedistPatternForImport 'vcruntime140.dll' 'x64')) $true
Check 'redist 14 x64 not x86' ($vc14x86 -match (Get-RedistPatternForImport 'vcruntime140.dll' 'x64')) $false
Check 'redist 14 x86' ($vc14x86 -match (Get-RedistPatternForImport 'msvcp140.dll' 'x86')) $true
Check 'redist 2008 x86' ($vc08 -match (Get-RedistPatternForImport 'msvcr90.dll' 'x86')) $true
Check 'redist 2008 not 14' ($vc14x86 -match (Get-RedistPatternForImport 'msvcr90.dll' 'x86')) $false

# ---------------- C# helpers ----------------
Check 'native compiles' (Initialize-Native) $true

# Synthetic Prefetch v30 (variant with metrics at 0x130 -> run count at 0xD0)
function New-Pf([int]$ver, [int]$metricsOff, [int]$countOff, [string]$exe, [string]$fullPath, [datetime[]]$runs, [int]$count) {
    $b = New-Object byte[] 0x400
    [BitConverter]::GetBytes($ver).CopyTo($b, 0)
    [Text.Encoding]::ASCII.GetBytes('SCCA').CopyTo($b, 4)
    [Text.Encoding]::Unicode.GetBytes($exe).CopyTo($b, 0x10)
    [BitConverter]::GetBytes($metricsOff).CopyTo($b, 0x54)
    for ($i = 0; $i -lt $runs.Count; $i++) { [BitConverter]::GetBytes($runs[$i].ToFileTimeUtc()).CopyTo($b, 0x80 + 8 * $i) }
    [BitConverter]::GetBytes($count).CopyTo($b, $countOff)
    $strs = [Text.Encoding]::Unicode.GetBytes("\VOLUME{01d0000000000000-aaaa}\WINDOWS\SYSTEM32\NTDLL.DLL`0$fullPath`0")
    [BitConverter]::GetBytes(0x200).CopyTo($b, 0x64)
    [BitConverter]::GetBytes($strs.Length).CopyTo($b, 0x68)
    $strs.CopyTo($b, 0x200)
    , $b
}
$r1 = [datetime]::new(2026, 12, 10, 18, 30, 0, [DateTimeKind]::Utc); $r2 = [datetime]::new(2026, 12, 1, 9, 0, 0, [DateTimeKind]::Utc)
$pf = [AppInv.Native]::ParseBytes((New-Pf 30 0x130 0xD0 'DISCORD.EXE' '\VOLUME{01d0000000000000-aaaa}\USERS\USER1\APPDATA\LOCAL\DISCORD\APP-1.0\DISCORD.EXE' @($r1, $r2) 57))
Check 'pf version' $pf.Version 30
Check 'pf exe' $pf.ExeName 'DISCORD.EXE'
Check 'pf runcount v30a' $pf.RunCount 57
Check 'pf runs' $pf.LastRunsUtc.Count 2
Check 'pf last run' $pf.LastRunsUtc[0] $r1
Check 'pf path' $pf.ExePath '\VOLUME{01d0000000000000-aaaa}\USERS\USER1\APPDATA\LOCAL\DISCORD\APP-1.0\DISCORD.EXE'
$pf2 = [AppInv.Native]::ParseBytes((New-Pf 31 0x128 0xC8 'OLLAMA.EXE' '\VOLUME{x}\PROGRAM FILES\OLLAMA\OLLAMA.EXE' @($r1) 4))
Check 'pf runcount v31b' $pf2.RunCount 4
Check 'pf v31 version' $pf2.Version 31
# 29-char truncated header name resolves to the full leaf
$long = 'VERYLONGEXECUTABLENAMEFORTEST.EXE'
$pf3 = [AppInv.Native]::ParseBytes((New-Pf 30 0x130 0xD0 $long.Substring(0, 29) "\VOLUME{x}\TOOLS\$long" @($r1) 1))
Check 'pf truncated name' $pf3.ExeName $long
$bad = New-Object byte[] 0x200
Check 'pf bad sig' ([AppInv.Native]::ParseBytes($bad).Error) 'no SCCA signature'
Check 'pf uncompressed passthrough' ([AppInv.Native]::Decompress([byte[]](1..20)).Length) 20
# Mapping prefetch path to an install folder
Check 'pf tail maps' ((Get-TailPath $pf.ExePath).StartsWith('\users\user1\appdata\local\discord')) $true

# Folder scan + PE import hints
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("appinv-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path (Join-Path $tmp 'resources') -Force | Out-Null
function New-FakePe([string]$path, [uint16]$machine, [string]$importText) {
    $b = New-Object byte[] 4096
    $b[0] = 0x4D; $b[1] = 0x5A
    [BitConverter]::GetBytes([int]0x80).CopyTo($b, 0x3C)
    [BitConverter]::GetBytes([uint32]0x00004550).CopyTo($b, 0x80)
    [BitConverter]::GetBytes($machine).CopyTo($b, 0x84)
    [Text.Encoding]::ASCII.GetBytes($importText).CopyTo($b, 0x400)
    [IO.File]::WriteAllBytes($path, $b)
}
New-FakePe (Join-Path $tmp 'App.exe') 0x8664 'KERNEL32.dll VCRUNTIME140.dll MSVCP140.dll'
New-FakePe (Join-Path $tmp 'Old32.exe') 0x14c 'MSVCR90.dll'
[IO.File]::WriteAllText((Join-Path $tmp 'resources\app.asar'), 'x')
[IO.File]::WriteAllText((Join-Path $tmp 'WebView2Loader.dll'), 'x')
[IO.File]::WriteAllText((Join-Path $tmp 'App.runtimeconfig.json'), '{"runtimeOptions":{"framework":{"name":"Microsoft.WindowsDesktop.App","version":"9.0.0"}}}')
New-Item -ItemType Directory -Path (Join-Path $tmp 'sub') | Out-Null
[IO.File]::WriteAllText((Join-Path $tmp 'sub\python314.dll'), 'x')
$loop = Join-Path $tmp 'loop'
try { New-Item -ItemType SymbolicLink -Path $loop -Target $tmp -ErrorAction Stop | Out-Null; $haveLink = $true } catch { $haveLink = $false }
$sr = [AppInv.Native]::Scan($tmp, 1000)
Check 'scan files' $sr.FileCount 6
Check 'scan not truncated' $sr.Truncated $false
Check 'scan exes' (@($sr.ExeNames | Sort-Object)) @('app.exe', 'old32.exe')
Check 'scan markers electron' ($sr.Markers -contains 'Electron') $true
Check 'scan markers webview2' ($sr.Markers -contains 'WebView2') $true
Check 'scan markers python' (@($sr.Markers | Where-Object { $_ -like 'Python (embedded*' }).Count) 1
Check 'scan runtimeconfig' $sr.RuntimeConfigs.Count 1
Check 'scan symlink skipped' $haveLink $true
$sr2 = [AppInv.Native]::Scan($tmp, 3)
Check 'scan truncates' $sr2.Truncated $true
Check 'machine x64' ([AppInv.Native]::Machine((Join-Path $tmp 'App.exe'))) 'x64'
Check 'machine x86' ([AppInv.Native]::Machine((Join-Path $tmp 'Old32.exe'))) 'x86'
$hints = @([AppInv.Native]::ImportHints([string[]]@((Join-Path $tmp 'App.exe'), (Join-Path $tmp 'Old32.exe'), (Join-Path $tmp 'WebView2Loader.dll'))) | Sort-Object)
Check 'import hints' $hints @('msvcp140.dll|x64', 'msvcr90.dll|x86', 'vcruntime140.dll|x64')
Remove-Item -LiteralPath $tmp -Recurse -Force

# JSON date rewrite used for Windows PowerShell 5.1 output
$j = '{"a":"\/Date(1765737000000)\/","b":"x"}'
$j2 = [regex]::Replace($j, '\\/Date\((-?\d+)\)\\/', { param($m) [DateTimeOffset]::FromUnixTimeMilliseconds([long]$m.Groups[1].Value).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ') })
Check 'json date' $j2 '{"a":"2025-12-14T18:30:00Z","b":"x"}'

Write-Host ("{0} passed, {1} failed" -f $pass, $fail)
if ($fail) { exit 1 }
