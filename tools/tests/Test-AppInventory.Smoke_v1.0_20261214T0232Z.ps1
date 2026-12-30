# End-to-end smoke test of Invoke-AppInventory with every Windows data source replaced by fixtures.
# Proves the glue code runs and the evidence lands on the right apps. Fixture data, not a live run.
param([string]$ScriptPath = (Join-Path $PSScriptRoot '../Get-AppInventory_v1.0_20261214T0232Z.ps1'))
$ErrorActionPreference = 'Continue'
$env:APPINV_NO_MAIN = '1'
. $ScriptPath

$root = Join-Path ([IO.Path]::GetTempPath()) ('appinv-smoke-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$pf = Join-Path $root 'pf'; $la = Join-Path $root 'la'; $win = Join-Path $root 'win'; $out = Join-Path $root 'out'
foreach ($d in "$pf/docker", "$la/discord/app-1.0/resources", "$pf/oldtool", "$root/appx/claude/app", "$root/appx/vclibs", "$win/Prefetch", "$win/appcompat/pca") { New-Item -ItemType Directory -Path $d -Force | Out-Null }
$env:OS = 'Windows_NT'; $env:SystemRoot = $win; $env:ProgramW6432 = $pf; $env:LOCALAPPDATA = $la; $env:APPDATA = (Join-Path $root 'roam'); $env:USERPROFILE = $root

function New-FakePe([string]$path, [uint16]$machine, [string]$importText) {
    $b = New-Object byte[] 4096; $b[0] = 0x4D; $b[1] = 0x5A
    [BitConverter]::GetBytes([int]0x80).CopyTo($b, 0x3C); [BitConverter]::GetBytes([uint32]0x00004550).CopyTo($b, 0x80)
    [BitConverter]::GetBytes($machine).CopyTo($b, 0x84); [Text.Encoding]::ASCII.GetBytes($importText).CopyTo($b, 0x400)
    [IO.File]::WriteAllBytes($path, $b)
}
New-FakePe "$pf/docker/Docker Desktop.exe" 0x8664 'VCRUNTIME140.dll'
New-FakePe "$pf/docker/com.docker.service" 0x8664 ''
New-FakePe "$la/discord/app-1.0/Discord.exe" 0x8664 ''
New-FakePe "$la/discord/Update.exe" 0x8664 ''
New-FakePe "$pf/oldtool/oldtool.exe" 0x14c 'MSVCR90.dll'
[IO.File]::WriteAllText("$la/discord/app-1.0/resources/app.asar", 'x')
New-FakePe "$root/appx/claude/app/Claude.exe" 0x8664 ''
@'
<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10" xmlns:uap5="http://schemas.microsoft.com/appx/manifest/uap/windows10/5">
  <Properties><DisplayName>Claude</DisplayName></Properties>
  <Applications><Application Id="Claude" Executable="app\Claude.exe">
    <Extensions><uap5:Extension Category="windows.startupTask" Executable="app\Claude.exe"><uap5:StartupTask TaskId="ClaudeStartup" Enabled="true" DisplayName="Claude"/></uap5:Extension></Extensions>
  </Application></Applications>
</Package>
'@ | Set-Content "$root/appx/claude/AppxManifest.xml"

$now = Get-Date
# Prefetch fixture: Discord ran 2 days ago (full path), oldtool by name only 400 days ago, Update.exe (background) today.
function New-Pf([string]$file, [string]$exe, [string]$fullPath, [datetime]$run, [int]$count) {
    $b = New-Object byte[] 0x400
    [BitConverter]::GetBytes(30).CopyTo($b, 0); [Text.Encoding]::ASCII.GetBytes('SCCA').CopyTo($b, 4)
    [Text.Encoding]::Unicode.GetBytes($exe).CopyTo($b, 0x10); [BitConverter]::GetBytes(0x130).CopyTo($b, 0x54)
    [BitConverter]::GetBytes($run.ToUniversalTime().ToFileTimeUtc()).CopyTo($b, 0x80); [BitConverter]::GetBytes($count).CopyTo($b, 0xD0)
    if ($fullPath) { $s = [Text.Encoding]::Unicode.GetBytes("$fullPath`0"); [BitConverter]::GetBytes(0x200).CopyTo($b, 0x64); [BitConverter]::GetBytes($s.Length).CopyTo($b, 0x68); $s.CopyTo($b, 0x200) }
    [IO.File]::WriteAllBytes((Join-Path "$win/Prefetch" $file), $b)
}
$laTail = (Get-TailPath $la).ToUpperInvariant()
New-Pf 'DISCORD.EXE-11111111.pf' 'DISCORD.EXE' "\VOLUME{01d9-aaaa}$laTail\DISCORD\APP-1.0\DISCORD.EXE" $now.AddDays(-2) 41
New-Pf 'OLDTOOL.EXE-22222222.pf' 'OLDTOOL.EXE' $null $now.AddDays(-400) 3
New-Pf 'UPDATE.EXE-33333333.pf' 'UPDATE.EXE' "\VOLUME{01d9-aaaa}$laTail\DISCORD\UPDATE.EXE" $now.AddHours(-1) 200
"$pf\docker\Docker Desktop.exe|$($now.AddDays(-10).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ss.fff'))" | Set-Content "$win/appcompat/pca/PcaAppLaunchDic.txt"

function New-W32([string]$name, [string]$ver, [string]$pub, [string]$loc, [string]$uninst, [string]$scope = 'Machine', [long]$kb = 0) {
    [pscustomobject]@{ Kind = 'Win32'; Name = $name; Version = $ver; Publisher = $pub; RegistryKey = "HKLM64\$name"; KeyName = $name; Scope = $scope
        InstallDate = $now.AddDays(-100); InstallDateSource = 'InstallDate'; InstallLocation = $loc; DisplayIcon = $null; UninstallString = $uninst; QuietUninstall = $false
        EstimatedSizeKB = $(if ($kb) { $kb } else { $null }); SystemComponent = $false; WindowsInstaller = $false; ParentKeyName = $null; ReleaseType = $null; NoRemove = $false
        PackageFullName = $null; PackageFamilyName = $null; IsFramework = $false; SignatureKind = $null; NonRemovable = $false; AppxDependencies = @(); ManifestApps = @()
        ManifestExtensions = @(); AppxStartupTasks = @(); InstalledForCurrentUser = $true }
}
function Read-Win32Entries([bool]$HaveNative) {
    New-W32 'Docker Desktop' '4.101.0' 'Docker Inc.' "$pf\docker" "`"$pf\docker\Docker Desktop Installer.exe`" uninstall" 'Machine' 2048000
    New-W32 'Discord' '1.0.9' 'Discord Inc.' $null "`"$la\discord\Update.exe`" --uninstall" 'User'
    New-W32 'Old Tool 1.2' '1.2' 'Nobody' "$pf\oldtool" $null
    New-W32 'Microsoft Visual C++ v14 Redistributable (x64) - 14.51.36247' '14.51.36247.0' 'Microsoft Corporation' $null 'MsiExec.exe /X{AAA}'
    New-W32 'Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161' '9.0.30729.6161' 'Microsoft Corporation' $null 'MsiExec.exe /X{BBB}'
    New-W32 'Grammarly for Windows' '1.2' 'Grammarly Inc.' $null $null
    New-W32 'Docker Desktop Extras' '4.101.0' 'Docker Inc.' "$pf\docker" $null
}
function Read-UserAssistRaw {
    $data = New-Object byte[] 72
    [BitConverter]::GetBytes(12).CopyTo($data, 4); [BitConverter]::GetBytes([uint32]3600000).CopyTo($data, 12)
    [BitConverter]::GetBytes($now.AddDays(-1).ToFileTimeUtc()).CopyTo($data, 60)
    [pscustomobject]@{ Guid = '{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}'; Name = (ConvertFrom-Rot13 'Claude_pzs8sxrjxfjjc!Claude'); Data = $data }
    [pscustomobject]@{ Guid = '{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}'; Name = (ConvertFrom-Rot13 'UEME_CTLSESSION'); Data = $data }
}
function Read-BamRaw {
    $d = New-Object byte[] 24; [BitConverter]::GetBytes($now.AddHours(-5).ToFileTimeUtc()).CopyTo($d, 0)
    [pscustomobject]@{ Sid = 'S-1-5-21-1'; Name = "\Device\HarddiskVolume3$((Get-TailPath $pf))\docker\Docker Desktop.exe"; Data = $d }
}
function Get-AppxPackage {
    $vclibs = [pscustomobject]@{ Name = 'Microsoft.VCLibs.140.00.UWPDesktop'; PackageFullName = 'Microsoft.VCLibs.140.00.UWPDesktop_14.0.33728.0_x64__8wekyb3d8bbwe'; PackageFamilyName = 'Microsoft.VCLibs.140.00.UWPDesktop_8wekyb3d8bbwe'; Version = '14.0.33728.0'; Publisher = 'CN=Microsoft Corporation'; InstallLocation = "$root/appx/vclibs"; IsFramework = $true; IsResourcePackage = $false; SignatureKind = 'Store'; NonRemovable = $false; Dependencies = @() }
    $claude = [pscustomobject]@{ Name = 'Claude'; PackageFullName = 'Claude_1.2.3.0_x64__pzs8sxrjxfjjc'; PackageFamilyName = 'Claude_pzs8sxrjxfjjc'; Version = '1.2.3.0'; Publisher = 'CN=Anthropic'; InstallLocation = "$root/appx/claude"; IsFramework = $false; IsResourcePackage = $false; SignatureKind = 'Store'; NonRemovable = $false; Dependencies = @([pscustomobject]@{ PackageFullName = $vclibs.PackageFullName }) }
    $vclibs; $claude
}
function Import-Module { }
function Get-Module { $null }
function Get-Command { $null }   # no winget in the fixture
function Get-ItemProperty { throw 'not in fixture' }
function Get-Service {
    [pscustomobject]@{ Name = 'com.docker.service'; ServicesDependedOn = @([pscustomobject]@{ Name = 'RpcSs' }); DependentServices = @() }
}
function Get-CimInstance([string]$ClassName) {
    switch ($ClassName) {
        'Win32_Process' {
            [pscustomobject]@{ Name = 'Discord.exe'; ProcessId = 10; ParentProcessId = 1; ExecutablePath = "$la\discord\app-1.0\Discord.exe"; CreationDate = $now.AddHours(-3); WorkingSetSize = 300MB }
            [pscustomobject]@{ Name = 'svchost.exe'; ProcessId = 11; ParentProcessId = 1; ExecutablePath = 'C:\Windows\System32\svchost.exe'; CreationDate = $now.AddHours(-30); WorkingSetSize = 10MB }
        }
        'Win32_Service' { [pscustomobject]@{ Name = 'com.docker.service'; DisplayName = 'Docker Desktop Service'; PathName = "`"$pf\docker\com.docker.service`""; StartMode = 'Auto'; DelayedAutoStart = $false; State = 'Running'; ProcessId = 50; StartName = 'LocalSystem' } }
        'Win32_SystemDriver' { [pscustomobject]@{ Name = 'nvlddmkm'; DisplayName = 'nvlddmkm'; PathName = 'C:\Windows\System32\DriverStore\nvlddmkm.sys'; StartMode = 'Manual'; State = 'Running' } }
        'Win32_PnPSignedDriver' { [pscustomobject]@{ DeviceName = 'NVIDIA GeForce RTX'; DriverProviderName = 'NVIDIA'; Manufacturer = 'NVIDIA'; DriverVersion = '32.0.15.6214'; InfName = 'oem12.inf'; DeviceClass = 'DISPLAY' } }
        'Win32_OperatingSystem' { [pscustomobject]@{ Caption = 'Fixture Windows 11'; Version = '10.0.26200'; BuildNumber = '26200'; LastBootUpTime = $now.AddDays(-1) } }
    }
}
function Get-ScheduledTask {
    $trig = [pscustomobject]@{ CimClass = [pscustomobject]@{ CimClassName = 'MSFT_TaskLogonTrigger' } }
    [pscustomobject]@{ TaskPath = '\'; TaskName = 'DiscordUpdate'; State = 'Ready'; Author = 'Discord'; Actions = @([pscustomobject]@{ Execute = "$la\discord\Update.exe"; ClassId = $null }); Triggers = @($trig) }
}
function Get-ScheduledTaskInfo { [pscustomobject]@{ LastRunTime = $now.AddHours(-6); NextRunTime = $now.AddHours(18); LastTaskResult = 0 } }

$OutputDir = $out
$NoFolderScan = $false; $NoWinget = $false; $MaxFilesPerApp = 150000; $WingetTimeoutSec = 10
$res = Invoke-AppInventory 6>$null 3>$null

$pass = 0; $fail = 0
function Check([string]$name, $actual, $expected) { if ($actual -eq $expected) { $script:pass++ } else { $script:fail++; Write-Host "FAIL $name : expected [$expected] got [$actual]" -ForegroundColor Red } }
Check 'csv written' (Test-Path $res.Csv) $true
Check 'json written' (Test-Path $res.Json) $true
$rows = Import-Csv $res.Csv
$j = Get-Content $res.Json -Raw | ConvertFrom-Json
$r = @{}; foreach ($x in $rows) { $r[$x.Name] = $x }
Check 'row count' $rows.Count 9
Check 'discord running' $r['Discord'].RunningNow 'True'
Check 'discord band' $r['Discord'].UsageBand 'running-now'
Check 'discord prefetch count' $r['Discord'].PrefetchRunCount '41'
Check 'discord bg update not usage' ($r['Discord'].PrefetchBackgroundLastRun -like '*(update.exe)') $true
Check 'discord folder from uninstaller' ($r['Discord'].InstallLocation -like '*discord') $true
Check 'discord task' ($r['Discord'].ScheduledTasks -like '\DiscordUpdate*') $true
Check 'discord updater' ($r['Discord'].Updaters -like '*task \DiscordUpdate*') $true
Check 'discord electron' ($r['Discord'].DependsOnRuntimes -like '*Electron*') $true
Check 'docker bam' ($r['Docker Desktop'].BamLastRun -ne '') $true
Check 'docker lastused source' $r['Docker Desktop'].LastUsedSource 'BAM'
Check 'docker pca' ($r['Docker Desktop'].PcaLastLaunch -ne '') $true
Check 'docker service' $r['Docker Desktop'].Services 'com.docker.service [Auto/Running]'
Check 'docker svc deps' $r['Docker Desktop'].ServicesDependOn 'RpcSs'
Check 'docker protected' ($r['Docker Desktop'].ProtectedReason -like '*Docker*') $true
Check 'docker size from estimate' $r['Docker Desktop'].SizeMB '2000'
Check 'docker autostart' $r['Docker Desktop'].AutoStartCount '1'
Check 'sibling gets bam' ($r['Docker Desktop Extras'].BamLastRun -ne '') $true
Check 'sibling named' $r['Docker Desktop Extras'].SharesFolderWith 'Docker Desktop'
Check 'primary names sibling' $r['Docker Desktop'].SharesFolderWith 'Docker Desktop Extras'
Check 'oldtool band' $r['Old Tool 1.2'].UsageBand 'older-than-365d'
Check 'oldtool by name' ($j.Apps | Where-Object { $_.Row.Name -eq 'Old Tool 1.2' }).Prefetch[0].Match 'exe-name'
Check 'grammarly no evidence' $r['Grammarly for Windows'].UsageBand 'no-evidence'
Check 'vc14 required by docker' ($r['Microsoft Visual C++ v14 Redistributable (x64) - 14.51.36247'].RequiredBy -like '*Docker Desktop (vcruntime140.dll x64)*') $true
Check 'vc2008 required by oldtool' ($r['Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161'].RequiredBy -like '*Old Tool 1.2 (msvcr90.dll x86)*') $true
Check 'claude friendly name' ($r.Keys -contains 'Claude [Claude]') $true
Check 'claude userassist' $r['Claude [Claude]'].UserAssistRunCount '12'
Check 'claude focus' $r['Claude [Claude]'].UserAssistFocusMin '60'
Check 'claude band' $r['Claude [Claude]'].UsageBand 'used-7d'
Check 'claude startup task' ($r['Claude [Claude]'].StartupEntries -like 'Claude\ClaudeStartup*') $true
$vcl = $rows | Where-Object { $_.Kind -eq 'AppX-Framework' }
Check 'vclibs required by claude' ($vcl.RequiredBy -like '*Claude (AppX dependency)*') $true
Check 'vclibs protected' ($vcl.ProtectedReason -like '*framework*') $true
Check 'json meta' $j.Meta.Tool 'Get-AppInventory'
Check 'json coverage prefetch' ($j.Coverage.Prefetch -like '3 files*') $true
Check 'json no Date() leftovers' ((Get-Content $res.Json -Raw) -match '\\/Date\(') $false
Check 'unmatched has no discord' (@($j.Unmatched.Prefetch).Count) 0
Check 'zip or warning' ([bool]$res.Zip -or ($j.Warnings -match 'Zip')) $true
Write-Host ("{0} passed, {1} failed" -f $pass, $fail)
Write-Host "Coverage:"; $j.Coverage | Format-List | Out-String | Write-Host
Write-Host "Warnings:"; $j.Warnings | ForEach-Object { Write-Host "  $_" }
Remove-Item -LiteralPath $root -Recurse -Force
if ($fail) { exit 1 }
