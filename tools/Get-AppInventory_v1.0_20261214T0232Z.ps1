<#
.SYNOPSIS
    Read-only inventory of every installed app on this PC, with usage, update and dependency evidence.

.DESCRIPTION
    Get-AppInventory v1.0 (built 2026-12-14T02:32Z).

    This script CHANGES NOTHING. It does not remove, disable, stop, update or reconfigure anything.
    The only things it creates are the output folder and the report files in it (plus the temporary
    C# compile that Add-Type always does in %TEMP%).

    For each installed app (Win32 registry entries, Store/AppX packages and AppX frameworks) it collects:
      Usage    Prefetch last-run times and run counts, UserAssist (Start/Explorer launches, focus time),
               BAM (Background Activity Moderator) last execution, PCA launch log (Windows 11),
               Program Compatibility Assistant store, running processes and their uptime,
               Start Menu shortcuts.
      Updates  winget installed/available versions (Microsoft.WinGet.Client module if present,
               otherwise winget.exe text output), and which updater services/tasks the app installs.
      Links    services (and the services they depend on / that depend on them), scheduled tasks
               (with last run), startup entries (with enabled/disabled state), AppX startup tasks,
               kernel drivers and signed PnP drivers, AppX dependencies and dependents,
               runtimes the app uses (VC++ by version and bitness from PE import tables, .NET from
               runtimeconfig.json, WebView2, Electron, CEF, Python, Java, Qt, CUDA, ViGEm).
      Size     EstimatedSize from the registry, otherwise a walk of the install folder.

    Outputs, in -OutputDir:
      AppInventory_<stampUTC>.csv   one row per app (open in Excel)
      AppInventory_<stampUTC>.json  the same rows with full detail, every raw evidence section,
                                    evidence that matched no app, and a coverage report
      AppInventory_<stampUTC>.zip   both files, for upload

    Run it from an elevated PowerShell for full coverage. Without admin it still runs; Prefetch, BAM,
    the PCA log and all-user AppX are then skipped and the coverage report says so.

.PARAMETER OutputDir
    Folder for the reports. Created if missing. Default: Documents\AppInventory.

.PARAMETER NoFolderScan
    Skip walking install folders. Faster, but loses folder sizes, exe-name matching and runtime detection.

.PARAMETER NoWinget
    Skip the winget query.

.PARAMETER MaxFilesPerApp
    Stop walking one app's folder after this many files (default 150000). Truncation is recorded.

.PARAMETER WingetTimeoutSec
    Give up on winget after this many seconds (default 240).

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Get-AppInventory_v1.0_20261214T0232Z.ps1 -OutputDir "$env:USERPROFILE\Documents\AppInventory"
#>
[CmdletBinding()]
param(
    [string]$OutputDir,
    [switch]$NoFolderScan,
    [switch]$NoWinget,
    [int]$MaxFilesPerApp = 150000,
    [int]$WingetTimeoutSec = 240
)

Set-StrictMode -Off
$ErrorActionPreference = 'Continue'
$script:ScriptVersion = '1.0'
$script:BuildStamp = '20261214T0232Z'

# ---------------------------------------------------------------------------------------------
# Native helpers (C#). Compiled once; every method is read-only.
# ---------------------------------------------------------------------------------------------
$script:NativeSource = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace AppInv
{
    public class ScanResult
    {
        public long TotalBytes;
        public int FileCount;
        public bool Truncated;
        public int DeniedDirs;
        public List<string> ExeNames = new List<string>();
        public List<string> TopExePaths = new List<string>();
        public List<string> Markers = new List<string>();
        public List<string> RuntimeConfigs = new List<string>();
    }

    public class PrefetchInfo
    {
        public string File;
        public string ExeName;
        public string ExePath;
        public int Version;
        public int RunCount = -1;
        public DateTime[] LastRunsUtc = new DateTime[0];
        public DateTime FileWriteUtc;
        public string Error;
    }

    public static class Native
    {
        // ---------------- folder walk ----------------
        static readonly Dictionary<string, string> MarkerFiles = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            {"vcruntime140.dll", "VC++ 14 runtime (app-local copy)"},
            {"msvcp140.dll", "VC++ 14 runtime (app-local copy)"},
            {"webview2loader.dll", "WebView2"},
            {"embeddedbrowserwebview.dll", "WebView2"},
            {"msedgewebview2.exe", "WebView2 runtime files"},
            {"app.asar", "Electron"},
            {"libcef.dll", "CEF (Chromium Embedded)"},
            {"jvm.dll", "Java runtime (bundled)"},
            {"qt6core.dll", "Qt 6"},
            {"qt5core.dll", "Qt 5"},
            {"vigemclient.dll", "ViGEm client"},
            {"unityplayer.dll", "Unity"},
            {"nvcuda.dll", "CUDA driver API"},
            {"node.exe", "Node.js (bundled or runtime)"},
            {"python.exe", "Python interpreter"},
            {"d3d12core.dll", "DirectX 12 Agility SDK"},
            {"gameinput.dll", "GameInput"},
            {"eossdk-win64-shipping.dll", "Epic Online Services SDK"},
            {"steam_api64.dll", "Steamworks API"},
            {"steam_api.dll", "Steamworks API"},
            {"galaxy64.dll", "GOG Galaxy SDK"},
            {"bink2w64.dll", "Bink video"}
        };

        public static ScanResult Scan(string root, int maxFiles)
        {
            ScanResult r = new ScanResult();
            HashSet<string> markers = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            HashSet<string> exes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (string.IsNullOrEmpty(root) || !Directory.Exists(root)) return r;
            Stack<string> stack = new Stack<string>();
            stack.Push(root);
            while (stack.Count > 0)
            {
                string dir = stack.Pop();
                string[] files = null, dirs = null;
                try { files = Directory.GetFiles(dir); } catch { r.DeniedDirs++; }
                try { dirs = Directory.GetDirectories(dir); } catch { }
                if (files != null)
                {
                    foreach (string f in files)
                    {
                        r.FileCount++;
                        try { r.TotalBytes += new FileInfo(f).Length; } catch { }
                        string name = Path.GetFileName(f);
                        string m;
                        if (MarkerFiles.TryGetValue(name, out m)) markers.Add(m);
                        if (name.StartsWith("python3", StringComparison.OrdinalIgnoreCase) && name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)) markers.Add("Python (embedded " + name + ")");
                        if (name.StartsWith("cudart64_", StringComparison.OrdinalIgnoreCase)) markers.Add("CUDA runtime (" + name + ")");
                        if (name.EndsWith(".runtimeconfig.json", StringComparison.OrdinalIgnoreCase) && r.RuntimeConfigs.Count < 8) r.RuntimeConfigs.Add(f);
                        if (name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                        {
                            if (exes.Count < 400) exes.Add(name.ToLowerInvariant());
                            if (r.TopExePaths.Count < 12 && string.Equals(dir.TrimEnd('\\'), root.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)) r.TopExePaths.Add(f);
                        }
                        if (r.FileCount >= maxFiles) { r.Truncated = true; break; }
                    }
                }
                if (r.Truncated) break;
                if (dirs != null)
                {
                    foreach (string d in dirs)
                    {
                        try
                        {
                            FileAttributes a = File.GetAttributes(d);
                            if ((a & FileAttributes.ReparsePoint) != 0) continue; // never follow junctions/symlinks
                        }
                        catch { continue; }
                        stack.Push(d);
                    }
                }
            }
            // If the root had no exe, take a few from one level down for import checks.
            if (r.TopExePaths.Count == 0)
            {
                try
                {
                    foreach (string d in Directory.GetDirectories(root))
                    {
                        foreach (string f in Directory.GetFiles(d, "*.exe"))
                        {
                            if (r.TopExePaths.Count < 8) r.TopExePaths.Add(f);
                        }
                        if (r.TopExePaths.Count >= 8) break;
                    }
                }
                catch { }
            }
            r.ExeNames.AddRange(exes);
            r.Markers.AddRange(markers);
            return r;
        }

        // ---------------- PE import hints ----------------
        static readonly string[] CrtNames = new string[] {
            "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "mfc140u.dll", "mfc140.dll",
            "msvcr120.dll", "msvcp120.dll", "msvcr110.dll", "msvcp110.dll", "msvcr100.dll", "msvcp100.dll",
            "msvcr90.dll", "msvcp90.dll", "microsoft.vc90.crt", "msvcr80.dll", "microsoft.vc80.crt",
            "mscoree.dll", "api-ms-win-crt-runtime-l1-1-0.dll"
        };

        static int IndexOfCI(byte[] hay, int len, byte[] needleLower)
        {
            int n = needleLower.Length;
            for (int i = 0; i + n <= len; i++)
            {
                int j = 0;
                for (; j < n; j++)
                {
                    byte c = hay[i + j];
                    if (c >= (byte)'A' && c <= (byte)'Z') c = (byte)(c + 32);
                    if (c != needleLower[j]) break;
                }
                if (j == n) return i;
            }
            return -1;
        }

        public static string Machine(string path)
        {
            try
            {
                using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (BinaryReader br = new BinaryReader(fs))
                {
                    if (fs.Length < 0x40) return "";
                    if (br.ReadUInt16() != 0x5A4D) return "";
                    fs.Position = 0x3C;
                    int pe = br.ReadInt32();
                    if (pe <= 0 || pe > fs.Length - 6) return "";
                    fs.Position = pe;
                    if (br.ReadUInt32() != 0x00004550) return "";
                    ushort m = br.ReadUInt16();
                    if (m == 0x14c) return "x86";
                    if (m == 0x8664) return "x64";
                    if (m == 0xAA64) return "arm64";
                    return "0x" + m.ToString("X");
                }
            }
            catch { return ""; }
        }

        // Returns "name|arch" strings for runtime DLLs named in the first 8 MB of each binary.
        public static string[] ImportHints(string[] files)
        {
            HashSet<string> found = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (files == null) return new string[0];
            byte[][] needles = new byte[CrtNames.Length][];
            for (int i = 0; i < CrtNames.Length; i++) needles[i] = Encoding.ASCII.GetBytes(CrtNames[i]);
            foreach (string f in files)
            {
                try
                {
                    string arch = Machine(f);
                    if (arch == "") continue;
                    byte[] buf;
                    int len;
                    using (FileStream fs = new FileStream(f, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                    {
                        len = (int)Math.Min(fs.Length, 8L * 1024 * 1024);
                        buf = new byte[len];
                        int read = 0;
                        while (read < len) { int k = fs.Read(buf, read, len - read); if (k <= 0) break; read += k; }
                        len = read;
                    }
                    for (int i = 0; i < needles.Length; i++)
                    {
                        if (IndexOfCI(buf, len, needles[i]) >= 0) found.Add(CrtNames[i] + "|" + arch);
                    }
                }
                catch { }
            }
            string[] o = new string[found.Count];
            found.CopyTo(o);
            return o;
        }

        // ---------------- Prefetch ----------------
        [DllImport("ntdll.dll")]
        static extern uint RtlGetCompressionWorkSpaceSize(ushort fmt, out uint ws, out uint fws);
        [DllImport("ntdll.dll")]
        static extern uint RtlDecompressBufferEx(ushort fmt, byte[] ub, int ubSize, byte[] cb, int cbSize, out int final, byte[] ws);

        public static byte[] Decompress(byte[] data)
        {
            if (data == null || data.Length < 8) return null;
            if (data[0] == (byte)'M' && data[1] == (byte)'A' && data[2] == (byte)'M')
            {
                int fmtByte = data[3];
                ushort fmt = (ushort)(fmtByte & 0x0F);
                bool crc = (fmtByte & 0xF0) != 0;
                int size = BitConverter.ToInt32(data, 4);
                int off = crc ? 12 : 8;
                if (size <= 0 || size > 64 * 1024 * 1024 || data.Length <= off) return null;
                byte[] cb = new byte[data.Length - off];
                Array.Copy(data, off, cb, 0, cb.Length);
                uint ws, fws;
                if (RtlGetCompressionWorkSpaceSize(fmt, out ws, out fws) != 0) return null;
                byte[] wsb = new byte[ws];
                byte[] ub = new byte[size];
                int fin;
                uint st = RtlDecompressBufferEx(fmt, ub, size, cb, cb.Length, out fin, wsb);
                if (st != 0) return null;
                return ub;
            }
            return data;
        }

        public static PrefetchInfo ParseBytes(byte[] b)
        {
            PrefetchInfo p = new PrefetchInfo();
            if (b == null || b.Length < 0x100) { p.Error = "short or undecodable"; return p; }
            if (Encoding.ASCII.GetString(b, 4, 4) != "SCCA") { p.Error = "no SCCA signature"; return p; }
            p.Version = BitConverter.ToInt32(b, 0);
            string name = Encoding.Unicode.GetString(b, 0x10, 60);
            int z = name.IndexOf('\0');
            if (z >= 0) name = name.Substring(0, z);
            p.ExeName = name;

            List<DateTime> runs = new List<DateTime>();
            int runOff = -1, runSlots = 1, countOff = -1;
            if (p.Version == 17) { runOff = 0x78; countOff = 0x90; }
            else if (p.Version == 23) { runOff = 0x80; countOff = 0x98; }
            else if (p.Version == 26) { runOff = 0x80; runSlots = 8; countOff = 0xD0; }
            else if (p.Version >= 30)
            {
                runOff = 0x80; runSlots = 8;
                int metricsOff = BitConverter.ToInt32(b, 0x54);
                if (metricsOff == 0x130) countOff = 0xD0;
                else if (metricsOff == 0x128) countOff = 0xC8;
            }
            if (runOff > 0)
            {
                for (int i = 0; i < runSlots; i++)
                {
                    int o = runOff + i * 8;
                    if (o + 8 > b.Length) break;
                    long ft = BitConverter.ToInt64(b, o);
                    if (ft > 0x01C0000000000000 && ft < 0x0300000000000000) runs.Add(DateTime.FromFileTimeUtc(ft));
                }
            }
            p.LastRunsUtc = runs.ToArray();
            if (countOff > 0 && countOff + 4 <= b.Length)
            {
                int c = BitConverter.ToInt32(b, countOff);
                if (c >= 0 && c < 1000000) p.RunCount = c;
            }

            // Filename strings: find the full path of the executable itself.
            try
            {
                int sOff = BitConverter.ToInt32(b, 0x64);
                int sLen = BitConverter.ToInt32(b, 0x68);
                if (sOff > 0 && sLen > 0 && sOff + sLen <= b.Length && !string.IsNullOrEmpty(name))
                {
                    string all = Encoding.Unicode.GetString(b, sOff, sLen);
                    foreach (string s in all.Split('\0'))
                    {
                        if (s.Length == 0) continue;
                        int slash = s.LastIndexOf('\\');
                        string leaf = slash >= 0 ? s.Substring(slash + 1) : s;
                        if (string.Equals(leaf, name, StringComparison.OrdinalIgnoreCase) ||
                            (name.Length >= 29 && leaf.StartsWith(name, StringComparison.OrdinalIgnoreCase)))
                        {
                            p.ExePath = s;
                            if (name.Length >= 29) p.ExeName = leaf;
                            break;
                        }
                    }
                }
            }
            catch { }
            return p;
        }

        public static PrefetchInfo ParseFile(string path)
        {
            PrefetchInfo p;
            try
            {
                byte[] raw = File.ReadAllBytes(path);
                p = ParseBytes(Decompress(raw));
            }
            catch (Exception e) { p = new PrefetchInfo(); p.Error = e.Message; }
            p.File = Path.GetFileName(path);
            try { p.FileWriteUtc = File.GetLastWriteTimeUtc(path); } catch { }
            return p;
        }

        // ---------------- registry key last-write time ----------------
        [DllImport("advapi32.dll", CharSet = CharSet.Unicode)]
        static extern int RegQueryInfoKey(Microsoft.Win32.SafeHandles.SafeRegistryHandle hKey, IntPtr lpClass, IntPtr lpcchClass,
            IntPtr lpReserved, IntPtr lpcSubKeys, IntPtr lpcbMaxSubKeyLen, IntPtr lpcbMaxClassLen, IntPtr lpcValues,
            IntPtr lpcbMaxValueNameLen, IntPtr lpcbMaxValueLen, IntPtr lpcbSecurityDescriptor, out long lpftLastWriteTime);

        public static DateTime KeyLastWriteUtc(Microsoft.Win32.RegistryKey k)
        {
            try
            {
                long ft;
                if (RegQueryInfoKey(k.Handle, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero,
                    IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, out ft) == 0 && ft > 0)
                    return DateTime.FromFileTimeUtc(ft);
            }
            catch { }
            return DateTime.MinValue;
        }
    }
}
'@

function Initialize-Native {
    if ('AppInv.Native' -as [type]) { return $true }
    try {
        if ($PSVersionTable.PSEdition -eq 'Core') {
            Add-Type -TypeDefinition $script:NativeSource -Language CSharp -ReferencedAssemblies 'Microsoft.Win32.Registry', 'Microsoft.Win32.Primitives' -ErrorAction Stop
        } else {
            Add-Type -TypeDefinition $script:NativeSource -Language CSharp -ErrorAction Stop
        }
        return $true
    } catch {
        try {
            Add-Type -TypeDefinition $script:NativeSource -Language CSharp -ErrorAction Stop
            return $true
        } catch {
            $script:Warnings.Add("C# helpers failed to compile ($($_.Exception.Message)); using slower PowerShell fallbacks, no Prefetch run counts.")
            return $false
        }
    }
}

# ---------------------------------------------------------------------------------------------
# Pure helpers (no system access; unit-tested)
# ---------------------------------------------------------------------------------------------
function ConvertFrom-Rot13([string]$s) {
    if (-not $s) { return $s }
    $sb = New-Object System.Text.StringBuilder $s.Length
    foreach ($ch in $s.ToCharArray()) {
        $c = [int]$ch
        if ($c -ge 65 -and $c -le 90) { $c = (($c - 65 + 13) % 26) + 65 }
        elseif ($c -ge 97 -and $c -le 122) { $c = (($c - 97 + 13) % 26) + 97 }
        [void]$sb.Append([char]$c)
    }
    $sb.ToString()
}

$script:KnownFolders = @{
    '{6D809377-6AF0-444B-8957-A3773F02200E}' = 'ProgramFilesX64'
    '{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}' = 'ProgramFilesX86'
    '{905E63B6-C1BF-494E-B29C-65B732D3D21A}' = 'ProgramFiles'
    '{F7F1ED05-9F6D-47A2-AAAE-29D317C6F066}' = 'ProgramFilesCommon'
    '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}' = 'System'
    '{D65231B0-B2F1-4857-A4CE-A8E7C6EA7D27}' = 'SystemX86'
    '{F38BF404-1D43-42F2-9305-67DE0B28FC23}' = 'Windows'
    '{0139D44E-6AFE-49F2-8690-3DAFCAE6FFB8}' = 'CommonPrograms'
    '{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}' = 'Programs'
    '{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}' = 'LocalAppData'
    '{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}' = 'RoamingAppData'
    '{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}' = 'ProgramData'
    '{9E3995AB-1F9C-4F13-B827-48B24B6C7174}' = 'UserPinned'
    '{5E6C858F-0E22-4760-9AFE-EA3317B67173}' = 'Profile'
    '{374DE290-123F-4565-9164-39C4925E467B}' = 'Downloads'
    '{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}' = 'Desktop'
    '{FDD39AD0-238F-46AF-ADB4-6C85480369C7}' = 'Documents'
}

function Resolve-KnownFolderPath([string]$p, [hashtable]$folderMap) {
    if (-not $p) { return $p }
    if ($p -match '^(\{[0-9A-Fa-f\-]{36}\})(\\.*)?$') {
        $guid = $Matches[1].ToUpperInvariant()
        $rest = $Matches[2]
        if ($script:KnownFolders.ContainsKey($guid)) {
            $key = $script:KnownFolders[$guid]
            if ($folderMap -and $folderMap.ContainsKey($key) -and $folderMap[$key]) { return ($folderMap[$key].TrimEnd('\') + $rest) }
        }
    }
    $p
}

# Pull the executable path out of a command line (service ImagePath, Run value, task action, uninstall string).
function Get-ExeFromCommand([string]$cmd) {
    if (-not $cmd) { return $null }
    $c = [Environment]::ExpandEnvironmentVariables($cmd.Trim())
    if ($c.StartsWith('\??\')) { $c = $c.Substring(4) }
    if ($c -match '^(?i)\\SystemRoot\\') { $c = $env:SystemRoot + $c.Substring(11) }
    if ($c -match '^(?i)system32\\') { $c = Join-Path $env:SystemRoot $c }
    if ($c.StartsWith('"')) {
        $end = $c.IndexOf('"', 1)
        if ($end -gt 1) { return $c.Substring(1, $end - 1) }
        return $c.Trim('"')
    }
    $m = [regex]::Match($c, '^(.+?\.(exe|com|bat|cmd|sys|dll|ps1|vbs|js|lnk))(\s|,|$)', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value }
    ($c -split '\s+')[0]
}

function Get-NormPath([string]$p) {
    if (-not $p) { return $null }
    $q = [Environment]::ExpandEnvironmentVariables($p.Trim().Trim('"'))
    $q = $q -replace '/', '\'
    $q = $q -replace '\\+$', ''
    $q.ToLowerInvariant()
}

# Path without drive or device prefix, for comparing C:\x with \Device\HarddiskVolume3\x and \VOLUME{..}\x.
function Get-TailPath([string]$p) {
    $n = Get-NormPath $p
    if (-not $n) { return $null }
    $n = $n -replace '^\\\\\?\\', ''
    $n = $n -replace '^\\device\\harddiskvolume\d+', ''
    $n = $n -replace '^\\volume\{[^}]+\}', ''
    $n = $n -replace '^[a-z]:', ''
    if (-not $n.StartsWith('\')) { $n = '\' + $n }
    $n
}

function Test-GenericDir([string]$normDir, [string[]]$genericTails) {
    if (-not $normDir) { return $true }
    $t = Get-TailPath $normDir
    if ($t -eq '\' -or $t.Length -lt 3) { return $true }
    if ($genericTails -contains $t) { return $true }
    if ($t -match '\\(package cache|installer|installshield installation information|temp|downloads)(\\|$)') { return $true }
    if ($t -match '^\\windows(\\|$)') { return $true }
    $false
}

function Test-BackgroundExe([string]$exeName) {
    if (-not $exeName) { return $false }
    $exeName -match '(?i)^(unins\d*|uninst.*|.*uninstall.*|setup.*|.*installer.*|install|.*update.*|.*crash.*|.*reporter.*|elevat.*|.*service.*|.*svc|.*helper.*|.*broker.*|.*telemetry.*|.*watchdog.*|.*notif.*)\.exe$'
}

function Get-PublisherToken([string]$pub) {
    if (-not $pub) { return $null }
    $p = $pub -replace '^CN=', ''
    $p = ($p -split ',')[0]
    $p = $p -replace '\(R\)|\(TM\)|®|™', ''
    $tok = ($p -split '[\s\.\-]+' | Where-Object { $_ -and $_ -notmatch '^(the|inc|llc|ltd|corp|corporation|co|gmbh|e\.u)$' } | Select-Object -First 1)
    if (-not $tok -or $tok.Length -lt 3) { return $null }
    if ($tok -match '^[0-9A-F]{8}$') { return $null } # Store publisher hash
    $tok.ToLowerInvariant()
}

# Parse winget text tables (list/upgrade). Column starts come from the header row.
function ConvertFrom-WingetTable([string[]]$lines) {
    $rows = New-Object System.Collections.Generic.List[object]
    $clean = foreach ($l in $lines) {
        if ($null -eq $l) { continue }
        $x = $l
        $cr = $x.LastIndexOf("`r")
        if ($cr -ge 0) { $x = $x.Substring($cr + 1) }
        $x.TrimEnd()
    }
    $clean = @($clean)
    $hdr = -1
    for ($i = 0; $i -lt $clean.Count - 1; $i++) {
        if ($clean[$i + 1] -match '^-{10,}$' -and $clean[$i] -match '\S+\s{2,}\S+') { $hdr = $i; break }
    }
    if ($hdr -lt 0) { return $rows }
    $header = $clean[$hdr]
    # Header may be preceded by spinner residue; anchor on the first word.
    $ms = [regex]::Matches($header, '\S+')
    $cols = @()
    foreach ($m in $ms) { $cols += [pscustomobject]@{ Name = $m.Value; Start = $m.Index } }
    $map = @('Name', 'Id', 'Version', 'Available', 'Source')
    for ($r = $hdr + 2; $r -lt $clean.Count; $r++) {
        $line = $clean[$r]
        if (-not $line -or $line.Length -le $cols[1].Start) { continue }
        if ($line -match '^\d+ (upgrades?|packages?) ') { continue }
        $vals = @{}
        for ($c = 0; $c -lt $cols.Count; $c++) {
            $s = $cols[$c].Start
            $e = if ($c -lt $cols.Count - 1) { $cols[$c + 1].Start } else { $line.Length }
            if ($s -ge $line.Length) { $v = '' } else { $v = $line.Substring($s, [Math]::Min($e, $line.Length) - $s).Trim() }
            $key = if ($c -lt $map.Count -and $cols.Count -ge 3) { $map[$c] } else { $cols[$c].Name }
            # Map localized or reordered headers by position: Name, Id, Version, [Available], Source
            $vals[$key] = $v
        }
        if ($cols.Count -eq 4) { $vals['Source'] = $vals['Available']; $vals['Available'] = '' }
        if (-not $vals['Id']) { continue }
        $rows.Add([pscustomobject]@{
            Name      = $vals['Name']
            Id        = $vals['Id']
            Version   = $vals['Version']
            Available = $vals['Available']
            Source    = $vals['Source']
            Truncated = ($vals['Name'] -match '…$' -or $vals['Id'] -match '…$')
        })
    }
    $rows
}

function Get-UsageBand($lastUsed, [bool]$running, [datetime]$now) {
    if ($running) { return 'running-now' }
    if (-not $lastUsed) { return 'no-evidence' }
    $d = ($now - [datetime]$lastUsed).TotalDays
    if ($d -le 7) { return 'used-7d' }
    if ($d -le 30) { return 'used-30d' }
    if ($d -le 90) { return 'used-90d' }
    if ($d -le 365) { return 'used-365d' }
    'older-than-365d'
}

$script:RuntimePatterns = @(
    @{ P = 'Visual C\+\+|VCRedist|VCLibs'; R = 'VC++ runtime' },
    @{ P = '\.NET|NET\.Native|NETCore|Desktop Runtime|ASP\.NET'; R = '.NET runtime' },
    @{ P = 'WebView2|Win32WebViewHost'; R = 'WebView2' },
    @{ P = 'WindowsAppRuntime|WinAppRuntime|UI\.Xaml|Windows App SDK'; R = 'Windows App SDK runtime' },
    @{ P = 'DirectX|GameInput|GamingServices|Xbox Service|XboxIdentityProvider'; R = 'gaming/DirectX runtime' },
    @{ P = 'ViGEm|Nefarius|HidHide|Virtual Gamepad'; R = 'virtual gamepad driver (Nefarius ViGEm)' },
    @{ P = '^Python |^Python\d|Python Launcher|PythonManager|PythonSoftwareFoundation'; R = 'Python runtime' },
    @{ P = 'Node\.js|^NVM for Windows'; R = 'Node.js runtime' },
    @{ P = 'Docker'; R = 'Docker' },
    @{ P = 'VirtualBox'; R = 'VirtualBox' },
    @{ P = 'Ollama'; R = 'Ollama' },
    @{ P = 'Tailscale'; R = 'Tailscale' },
    @{ P = 'WindowsSubsystemForLinux|Windows Subsystem for Linux'; R = 'WSL' },
    @{ P = 'NVIDIA (Graphics Driver|HD Audio|USBC|PhysX|CUDA|FrameView)|NVIDIAControlPanel'; R = 'NVIDIA driver/GPU runtime' },
    @{ P = 'CUDA|Nsight'; R = 'CUDA toolchain' },
    @{ P = 'Chipset|Serial IO|Realtek .*Driver|Intel\(R\).*Driver|USB Driver|Driver$|Bus Driver'; R = 'hardware driver' },
    @{ P = '^Git$|^Git version'; R = 'Git toolchain' },
    @{ P = 'Epic Online Services|Rockstar Games SDK'; R = 'game platform SDK' },
    @{ P = 'Application Compatibility Fix Database'; R = 'Windows compatibility data' },
    @{ P = 'DesktopAppInstaller|Winget\.Source'; R = 'winget / App Installer' }
)

function Get-RuntimeReason([string]$name) {
    foreach ($rp in $script:RuntimePatterns) { if ($name -match $rp.P) { return $rp.R } }
    $null
}

# Map a CRT import hint to the redistributable display-name pattern it needs.
function Get-RedistPatternForImport([string]$dll, [string]$arch) {
    $a = if ($arch -eq 'x86') { 'x86' } else { 'x64' }
    switch -Regex ($dll) {
        '^(vcruntime140|vcruntime140_1|msvcp140|mfc140u?|api-ms-win-crt)' { return "Visual C\+\+ (v14|2015|2017|2019|2022).*\($a\)|Visual C\+\+ (v14|2015|2017|2019|2022).*$a" }
        '^msv(cr|cp)120' { return "Visual C\+\+ 2013.*$a" }
        '^msv(cr|cp)110' { return "Visual C\+\+ 2012.*$a" }
        '^msv(cr|cp)100' { return "Visual C\+\+ 2010.*$a" }
        '^(msv(cr|cp)90|microsoft\.vc90)' { return "Visual C\+\+ 2008.*$a" }
        '^(msvcr80|microsoft\.vc80)' { return "Visual C\+\+ 2005.*$a" }
    }
    $null
}


# ---------------------------------------------------------------------------------------------
# Registry readers (read-only; separate so tests can stand in for them)
# ---------------------------------------------------------------------------------------------
function Read-Win32Entries([bool]$HaveNative) {
    $uninstallRoots = @(
        @{ Hive = 'LocalMachine'; View = 'Registry64'; Path = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'; Label = 'HKLM64' },
        @{ Hive = 'LocalMachine'; View = 'Registry32'; Path = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'; Label = 'HKLM32' },
        @{ Hive = 'CurrentUser'; View = 'Registry64'; Path = 'Software\Microsoft\Windows\CurrentVersion\Uninstall'; Label = 'HKCU' },
        @{ Hive = 'CurrentUser'; View = 'Registry32'; Path = 'Software\Microsoft\Windows\CurrentVersion\Uninstall'; Label = 'HKCU32' }
    )
    $seenKeys = @{}
    foreach ($ur in $uninstallRoots) {
        try {
            $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]$ur.Hive, [Microsoft.Win32.RegistryView]$ur.View)
            $root = $base.OpenSubKey($ur.Path)
            if (-not $root) { continue }
            foreach ($kn in $root.GetSubKeyNames()) {
                $k = $root.OpenSubKey($kn)
                if (-not $k) { continue }
                $dn = $k.GetValue('DisplayName')
                if (-not $dn) { $k.Close(); continue }
                $dedupe = "$($ur.Hive)|$kn|$dn"
                if ($seenKeys.ContainsKey($dedupe)) { $k.Close(); continue }  # HKCU 32/64 views can alias
                $seenKeys[$dedupe] = $true
                $instDate = $null; $instSrc = $null
                $idRaw = [string]$k.GetValue('InstallDate')
                if ($idRaw -match '^(\d{4})(\d{2})(\d{2})$') {
                    try { $instDate = [datetime]::new([int]$Matches[1], [int]$Matches[2], [int]$Matches[3]); $instSrc = 'InstallDate' } catch { }
                }
                if (-not $instDate -and $HaveNative) {
                    $lw = [AppInv.Native]::KeyLastWriteUtc($k)
                    if ($lw -gt [datetime]::MinValue) { $instDate = $lw.ToLocalTime(); $instSrc = 'RegistryKeyLastWrite' }
                }
                $est = $k.GetValue('EstimatedSize')
                [pscustomobject]@{
                    Kind                = 'Win32'
                    Name                = [string]$dn
                    Version             = [string]$k.GetValue('DisplayVersion')
                    Publisher           = [string]$k.GetValue('Publisher')
                    RegistryKey         = "$($ur.Label)\$kn"
                    KeyName             = $kn
                    Scope               = $(if ($ur.Hive -eq 'CurrentUser') { 'User' } else { 'Machine' })
                    InstallDate         = $instDate
                    InstallDateSource   = $instSrc
                    InstallLocation     = [string]$k.GetValue('InstallLocation')
                    DisplayIcon         = [string]$k.GetValue('DisplayIcon')
                    UninstallString     = [string]$k.GetValue('UninstallString')
                    QuietUninstall      = [bool]$k.GetValue('QuietUninstallString')
                    EstimatedSizeKB     = $(if ($est -is [int]) { [long]$est } else { $null })
                    SystemComponent     = ([int]$k.GetValue('SystemComponent', 0) -eq 1)
                    WindowsInstaller    = ([int]$k.GetValue('WindowsInstaller', 0) -eq 1)
                    ParentKeyName       = [string]$k.GetValue('ParentKeyName')
                    ReleaseType         = [string]$k.GetValue('ReleaseType')
                    NoRemove            = ([int]$k.GetValue('NoRemove', 0) -eq 1)
                    PackageFullName     = $null
                    PackageFamilyName   = $null
                    IsFramework         = $false
                    SignatureKind       = $null
                    NonRemovable        = $false
                    AppxDependencies    = @()
                    ManifestApps        = @()
                    ManifestExtensions  = @()
                    AppxStartupTasks    = @()
                    InstalledForCurrentUser = $true
                }
                $k.Close()
            }
            $root.Close()
        } catch {
            $script:Warnings.Add("Uninstall key $($ur.Label): $($_.Exception.Message)")
        }
    }
}

function Read-UserAssistRaw {
    $uaRoot = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist'
    foreach ($g in (Get-ChildItem -LiteralPath $uaRoot -ErrorAction Stop)) {
        $ck = Join-Path $g.PSPath 'Count'
        if (-not (Test-Path $ck)) { continue }
        $key = Get-Item -LiteralPath $ck
        foreach ($vn in $key.GetValueNames()) { [pscustomobject]@{ Guid = $g.PSChildName; Name = $vn; Data = $key.GetValue($vn) } }
    }
}

function Read-BamRaw {
    foreach ($bp in @('HKLM:\SYSTEM\CurrentControlSet\Services\bam\State\UserSettings', 'HKLM:\SYSTEM\CurrentControlSet\Services\bam\UserSettings')) {
        try {
            foreach ($sk in (Get-ChildItem -LiteralPath $bp -ErrorAction Stop)) {
                $key = Get-Item -LiteralPath $sk.PSPath
                foreach ($vn in $key.GetValueNames()) { [pscustomobject]@{ Sid = $sk.PSChildName; Name = $vn; Data = $key.GetValue($vn) } }
            }
        } catch { }
    }
}

# ---------------------------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------------------------
function Invoke-AppInventory {
    $script:Warnings = New-Object System.Collections.Generic.List[string]
    $Coverage = [ordered]@{}
    $Now = Get-Date
    $NowUtc = $Now.ToUniversalTime()
    $Stamp = $NowUtc.ToString('yyyyMMddTHHmmssZ')
    $t0 = Get-Date

    function Step([string]$msg) { Write-Host ("[{0:HH:mm:ss}] {1}" -f (Get-Date), $msg) -ForegroundColor Cyan }

    if ($env:OS -ne 'Windows_NT') { throw 'This script reads Windows-only data and must run on Windows.' }

    $IsAdmin = $false
    try { $IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { }
    if (-not $IsAdmin) {
        Write-Warning 'Not elevated. Prefetch, BAM, the PCA launch log and all-user AppX will be skipped. For full coverage, run from "Windows PowerShell (Admin)".'
    }
    $Coverage['Elevated'] = $IsAdmin

    if (-not $OutputDir) {
        $docs = [Environment]::GetFolderPath('MyDocuments'); if (-not $docs) { $docs = $env:USERPROFILE }
        $OutputDir = Join-Path $docs 'AppInventory'
    }
    $null = New-Item -ItemType Directory -Path $OutputDir -Force -ErrorAction Stop
    $OutputDir = (Resolve-Path -LiteralPath $OutputDir).Path

    $HaveNative = Initialize-Native
    $Coverage['NativeHelpers'] = $HaveNative

    $FolderMap = @{
        ProgramFilesX64    = $(if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles })
        ProgramFilesX86    = ${env:ProgramFiles(x86)}
        ProgramFiles       = $env:ProgramFiles
        ProgramFilesCommon = $env:CommonProgramFiles
        System             = [Environment]::GetFolderPath('System')
        SystemX86          = [Environment]::GetFolderPath('SystemX86')
        Windows            = $env:SystemRoot
        CommonPrograms     = [Environment]::GetFolderPath('CommonPrograms')
        Programs           = [Environment]::GetFolderPath('Programs')
        LocalAppData       = $env:LOCALAPPDATA
        RoamingAppData     = $env:APPDATA
        ProgramData        = $env:ProgramData
        UserPinned         = (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned')
        Profile            = $env:USERPROFILE
        Downloads          = (Join-Path $env:USERPROFILE 'Downloads')
        Desktop            = [Environment]::GetFolderPath('Desktop')
        Documents          = [Environment]::GetFolderPath('MyDocuments')
    }

    $GenericTails = @(
        '\program files', '\program files (x86)', '\programdata', '\users', '\program files\common files',
        '\program files (x86)\common files', '\program files\windowsapps', '\program files\microsoft',
        '\program files (x86)\microsoft'
    ) + @(
        (Get-TailPath $env:USERPROFILE), (Get-TailPath $env:LOCALAPPDATA), (Get-TailPath $env:APPDATA),
        (Get-TailPath (Join-Path $env:LOCALAPPDATA 'Programs')), (Get-TailPath (Join-Path $env:LOCALAPPDATA 'Microsoft')),
        (Get-TailPath (Join-Path $env:APPDATA 'Microsoft')), (Get-TailPath (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps'))
    ) | Where-Object { $_ }

    $Wsh = $null
    try { $Wsh = New-Object -ComObject WScript.Shell } catch { $script:Warnings.Add('WScript.Shell unavailable; .lnk shortcuts not resolved.') }
    function Resolve-Lnk([string]$path) {
        if (-not $Wsh) { return $null }
        try { $s = $Wsh.CreateShortcut($path); if ($s.TargetPath) { return $s.TargetPath } } catch { }  # CreateShortcut on an existing file only reads it
        $null
    }

    # -------------------------------------------------------------------- installed apps
    Step 'Reading installed Win32 programs from the registry'
    $Apps = New-Object System.Collections.Generic.List[object]
    foreach ($e in @(Read-Win32Entries $HaveNative)) { $Apps.Add($e) }
    $Coverage['Win32Entries'] = ($Apps | Measure-Object).Count

    Step 'Reading Store/AppX packages and manifests'
    $appxAll = $null; $appxScope = 'CurrentUser'
    try {
        if ($PSVersionTable.PSEdition -eq 'Core') { Import-Module Appx -UseWindowsPowerShell -ErrorAction SilentlyContinue 3>$null }
        if ($IsAdmin) { try { $appxAll = @(Get-AppxPackage -AllUsers -ErrorAction Stop); $appxScope = 'AllUsers' } catch { $script:Warnings.Add("Get-AppxPackage -AllUsers failed: $($_.Exception.Message)") } }
        $appxMine = @(Get-AppxPackage -ErrorAction Stop)
        if (-not $appxAll) { $appxAll = $appxMine }
        $mineSet = @{}; foreach ($p in $appxMine) { $mineSet[$p.PackageFullName] = $true }
        $startupStateRoot = 'HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData'
        foreach ($p in $appxAll) {
            if ($p.IsResourcePackage) { continue }
            $mApps = @(); $mExt = @(); $mStart = @(); $disp = $null
            $manifestPath = if ($p.InstallLocation) { Join-Path $p.InstallLocation 'AppxManifest.xml' } else { $null }
            try {
                if ($manifestPath -and (Test-Path -LiteralPath $manifestPath)) {
                    [xml]$manifestXml = Get-Content -LiteralPath $manifestPath -Raw -ErrorAction Stop
                    $dn = $manifestXml.SelectSingleNode("//*[local-name()='Properties']/*[local-name()='DisplayName']")
                    if ($dn -and $dn.InnerText -and $dn.InnerText -notmatch '^ms-resource:') { $disp = $dn.InnerText }
                    foreach ($a in $manifestXml.SelectNodes("//*[local-name()='Application']")) {
                        $mApps += [pscustomobject]@{ Id = $a.GetAttribute('Id'); Executable = $a.GetAttribute('Executable'); Aumid = "$($p.PackageFamilyName)!$($a.GetAttribute('Id'))" }
                    }
                    foreach ($e in $manifestXml.SelectNodes("//*[local-name()='Extension']")) {
                        $cat = $e.GetAttribute('Category'); if ($cat) { $mExt += $cat }
                    }
                    foreach ($st in $manifestXml.SelectNodes("//*[local-name()='StartupTask']")) {
                        $tid = $st.GetAttribute('TaskId'); $def = $st.GetAttribute('Enabled')
                        $state = $null
                        try {
                            $sv = (Get-ItemProperty -LiteralPath "$startupStateRoot\$($p.PackageFamilyName)\$tid" -ErrorAction Stop).State
                            $state = switch ([int]$sv) { 0 { 'Disabled' } 1 { 'DisabledByUser' } 2 { 'Enabled' } 3 { 'DisabledByPolicy' } 4 { 'EnabledByPolicy' } default { "State$sv" } }
                        } catch { $state = $(if ($def -eq 'true') { 'Enabled (manifest default)' } else { 'Disabled (manifest default)' }) }
                        $mStart += [pscustomobject]@{ TaskId = $tid; Executable = $st.ParentNode.GetAttribute('Executable'); State = $state }
                    }
                }
            } catch { }
            $deps = @(); try { $deps = @($p.Dependencies | ForEach-Object { $_.PackageFullName } | Where-Object { $_ }) } catch { }
            $Apps.Add([pscustomobject]@{
                Kind                = $(if ($p.IsFramework) { 'AppX-Framework' } else { 'AppX' })
                Name                = [string]$p.Name
                Version             = [string]$p.Version
                Publisher           = [string]$p.Publisher
                RegistryKey         = $null
                KeyName             = $null
                Scope               = $appxScope
                InstallDate         = $(try { if ($p.InstallLocation -and (Test-Path -LiteralPath $p.InstallLocation)) { (Get-Item -LiteralPath $p.InstallLocation -Force).CreationTime } } catch { $null })
                InstallDateSource   = 'PackageFolderCreated'
                InstallLocation     = [string]$p.InstallLocation
                DisplayIcon         = $null
                UninstallString     = $null
                QuietUninstall      = $false
                EstimatedSizeKB     = $null
                SystemComponent     = $false
                WindowsInstaller    = $false
                ParentKeyName       = $null
                ReleaseType         = $null
                NoRemove            = $false
                PackageFullName     = [string]$p.PackageFullName
                PackageFamilyName   = [string]$p.PackageFamilyName
                IsFramework         = [bool]$p.IsFramework
                SignatureKind       = [string]$p.SignatureKind
                NonRemovable        = [bool]$p.NonRemovable
                AppxDependencies    = $deps
                ManifestApps        = $mApps
                ManifestExtensions  = @($mExt | Select-Object -Unique)
                AppxStartupTasks    = $mStart
                InstalledForCurrentUser = [bool]$mineSet[$p.PackageFullName]
                FriendlyName        = $disp
            })
        }
        $Coverage['AppxScope'] = $appxScope
    } catch {
        $script:Warnings.Add("AppX inventory failed: $($_.Exception.Message). If this is PowerShell 7, run the command with powershell.exe (Windows PowerShell 5.1).")
        $Coverage['AppxScope'] = 'failed'
    }
    $Coverage['AppxEntries'] = @($Apps | Where-Object { $_.Kind -like 'AppX*' }).Count

    # -------------------------------------------------------------------- folders, exes, size, runtimes
    Step "Mapping install folders ($(($Apps | Measure-Object).Count) apps)"
    $i = 0
    foreach ($a in $Apps) {
        $dirs = New-Object System.Collections.Generic.List[string]
        $cands = @()
        if ($a.InstallLocation) { $cands += $a.InstallLocation }
        if ($a.DisplayIcon) { $di = Get-ExeFromCommand (($a.DisplayIcon -split ',')[0]); if ($di) { $cands += (Split-Path $di -Parent) } }
        if ($a.UninstallString -and $a.UninstallString -notmatch '(?i)msiexec|rundll32') { $ue = Get-ExeFromCommand $a.UninstallString; if ($ue) { $cands += (Split-Path $ue -Parent) } }
        foreach ($c in $cands) {
            $n = Get-NormPath $c
            if (-not $n) { continue }
            if ($n -match '\.(exe|ico|dll)$') { $n = Get-NormPath (Split-Path $n -Parent) }
            if (Test-GenericDir $n $GenericTails) { continue }
            if (-not $dirs.Contains($n)) { $dirs.Add($n) }
        }
        $a | Add-Member -NotePropertyName Dirs -NotePropertyValue $dirs -Force
        $a | Add-Member -NotePropertyName ExeNames -NotePropertyValue (New-Object System.Collections.Generic.List[string]) -Force
        foreach ($ma in $a.ManifestApps) { if ($ma.Executable) { $a.ExeNames.Add((Split-Path $ma.Executable -Leaf).ToLowerInvariant()) } }
    }

    # Start Menu shortcuts: count per app, and borrow a folder for apps that list none.
    $startMenuDirs = @([Environment]::GetFolderPath('CommonPrograms'), [Environment]::GetFolderPath('Programs')) | Where-Object { $_ -and (Test-Path $_) }
    $Shortcuts = @()
    foreach ($sd in $startMenuDirs) {
        foreach ($lnk in (Get-ChildItem -LiteralPath $sd -Recurse -Filter *.lnk -Force -ErrorAction SilentlyContinue)) {
            $tgt = Resolve-Lnk $lnk.FullName
            $Shortcuts += [pscustomobject]@{ Name = $lnk.BaseName; Path = $lnk.FullName; Target = $tgt; TargetTail = (Get-TailPath $tgt) }
        }
    }
    $Coverage['StartMenuShortcuts'] = $Shortcuts.Count
    foreach ($a in ($Apps | Where-Object { $_.Kind -eq 'Win32' -and $_.Dirs.Count -eq 0 })) {
        $nm = ($a.Name -replace '\s+\d[\d\.]*.*$', '').Trim().ToLowerInvariant()
        if ($nm.Length -lt 3) { continue }
        foreach ($s in $Shortcuts) {
            if (-not $s.Target -or $s.Target -notmatch '\.exe$') { continue }
            $sn = $s.Name.ToLowerInvariant()
            if ($sn -eq $nm -or $sn.StartsWith($nm) -or $nm.StartsWith($sn)) {
                $d = Get-NormPath (Split-Path $s.Target -Parent)
                if (-not (Test-GenericDir $d $GenericTails) -and -not $a.Dirs.Contains($d)) { $a.Dirs.Add($d) }
            }
        }
    }

    # Index: tail path of each app folder -> app. Lookup walks up the path, so the deepest folder wins.
    $DirHash = @{}
    foreach ($a in $Apps) { $a | Add-Member -NotePropertyName FolderSiblings -NotePropertyValue (New-Object System.Collections.Generic.List[object]) -Force }
    foreach ($a in $Apps) {
        foreach ($d in $a.Dirs) {
            $t = Get-TailPath $d
            if (-not $t) { continue }
            if (-not $DirHash.ContainsKey($t)) { $DirHash[$t] = $a }
            elseif ($DirHash[$t] -ne $a -and -not $DirHash[$t].FolderSiblings.Contains($a)) { $DirHash[$t].FolderSiblings.Add($a) }  # e.g. two entries for one Python install
        }
    }
    function Find-AppByPath([string]$path) {
        $t = Get-TailPath $path
        while ($t -and $t.Length -gt 1) {
            if ($DirHash.ContainsKey($t)) { return $DirHash[$t] }
            $ix = $t.LastIndexOf('\')
            if ($ix -le 0) { break }
            $t = $t.Substring(0, $ix)
        }
        $null
    }
    $PfnIndex = @{}
    foreach ($a in $Apps) { if ($a.PackageFamilyName) { if (-not $PfnIndex.ContainsKey($a.PackageFamilyName.ToLowerInvariant()) -or -not $a.IsFramework) { $PfnIndex[$a.PackageFamilyName.ToLowerInvariant()] = $a } } }
    function Find-AppByPfn([string]$s) {
        if (-not $s) { return $null }
        $pfn = ($s -split '!')[0].ToLowerInvariant()
        if ($PfnIndex.ContainsKey($pfn)) { return $PfnIndex[$pfn] }
        $null
    }

    foreach ($a in $Apps) { $a | Add-Member -NotePropertyName StartMenuShortcuts -NotePropertyValue 0 -Force }
    foreach ($s in $Shortcuts) { if ($s.Target) { $hit = Find-AppByPath $s.Target; if ($hit) { $hit.StartMenuShortcuts++ } } }

    if (-not $NoFolderScan) {
        Step 'Walking install folders for size, executables and runtimes (the longest step)'
    }
    $i = 0; $total = ($Apps | Measure-Object).Count
    foreach ($a in $Apps) {
        $i++
        Write-Progress -Activity 'Scanning install folders' -Status $a.Name -PercentComplete ([int](100 * $i / [Math]::Max(1, $total)))
        $sizeBytes = $null; $sizeSrc = $null; $truncated = $false; $markers = @(); $rtc = @(); $imports = @(); $topExes = @()
        if ($a.EstimatedSizeKB) { $sizeBytes = [long]$a.EstimatedSizeKB * 1024; $sizeSrc = 'EstimatedSize' }
        if (-not $NoFolderScan -and $a.Dirs.Count -gt 0) {
            $scanned = 0L
            foreach ($d0 in $a.Dirs) {
                if (-not (Test-Path -LiteralPath $d0)) { continue }
                $d = (Resolve-Path -LiteralPath $d0 -ErrorAction SilentlyContinue).ProviderPath
                if (-not $d) { continue }
                if ($HaveNative) {
                    $r = [AppInv.Native]::Scan($d, $MaxFilesPerApp)
                    $scanned += $r.TotalBytes
                    if ($r.Truncated) { $truncated = $true }
                    foreach ($e in $r.ExeNames) { if (-not $a.ExeNames.Contains($e)) { $a.ExeNames.Add($e) } }
                    $markers += $r.Markers
                    $rtc += $r.RuntimeConfigs
                    $topExes += $r.TopExePaths
                } else {
                    $files = @(Get-ChildItem -LiteralPath $d -Recurse -File -Force -ErrorAction SilentlyContinue | Select-Object -First $MaxFilesPerApp)
                    if ($files.Count -ge $MaxFilesPerApp) { $truncated = $true }
                    $scanned += ($files | Measure-Object Length -Sum).Sum
                    foreach ($f in $files) { if ($f.Extension -eq '.exe' -and $a.ExeNames.Count -lt 400 -and -not $a.ExeNames.Contains($f.Name.ToLowerInvariant())) { $a.ExeNames.Add($f.Name.ToLowerInvariant()) } }
                }
            }
            if (-not $sizeBytes -and $scanned -gt 0) { $sizeBytes = $scanned; $sizeSrc = $(if ($truncated) { 'FolderScan (truncated)' } else { 'FolderScan' }) }
            elseif ($scanned -gt 0) { $a | Add-Member -NotePropertyName FolderBytes -NotePropertyValue $scanned -Force }
        }
        $fw = @()
        foreach ($rc in ($rtc | Select-Object -First 8)) {
            try {
                $j = Get-Content -LiteralPath $rc -Raw -ErrorAction Stop | ConvertFrom-Json
                $ro = $j.runtimeOptions
                $list = @(); if ($ro.framework) { $list += $ro.framework }; if ($ro.frameworks) { $list += $ro.frameworks }
                foreach ($f in $list) { if ($f.name) { $fw += "$($f.name) $($f.version)" } }
                if ($ro.includedFrameworks) { $fw += 'self-contained .NET' }
            } catch { }
        }
        if ($HaveNative -and $topExes.Count -gt 0) { $imports = @([AppInv.Native]::ImportHints([string[]]($topExes | Select-Object -First 12))) }
        $a | Add-Member -NotePropertyName SizeBytes -NotePropertyValue $sizeBytes -Force
        $a | Add-Member -NotePropertyName SizeSource -NotePropertyValue $sizeSrc -Force
        $a | Add-Member -NotePropertyName RuntimeMarkers -NotePropertyValue @($markers | Select-Object -Unique) -Force
        $a | Add-Member -NotePropertyName DotNetFrameworks -NotePropertyValue @($fw | Select-Object -Unique) -Force
        $a | Add-Member -NotePropertyName ImportHints -NotePropertyValue @($imports | Sort-Object -Unique) -Force
    }
    Write-Progress -Activity 'Scanning install folders' -Completed

    # -------------------------------------------------------------------- usage evidence
    $Raw = [ordered]@{}

    Step 'Reading Prefetch'
    $PrefetchRecs = @()
    $pfDir = Join-Path $env:SystemRoot 'Prefetch'
    try {
        $ep = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters' -ErrorAction Stop).EnablePrefetcher
        $Coverage['EnablePrefetcher'] = $ep
    } catch { $Coverage['EnablePrefetcher'] = 'unknown' }
    try {
        $pfFiles = @(Get-ChildItem -LiteralPath $pfDir -Filter *.pf -Force -ErrorAction Stop)
        foreach ($f in $pfFiles) {
            if ($HaveNative) {
                $p = [AppInv.Native]::ParseFile($f.FullName)
                $last = $null; if ($p.LastRunsUtc.Length -gt 0) { $last = ($p.LastRunsUtc | Sort-Object -Descending | Select-Object -First 1).ToLocalTime() }
                if (-not $last) { $last = $f.LastWriteTime }
                $exe = $p.ExeName; if (-not $exe) { $exe = ($f.BaseName -replace '-[0-9A-F]{8}$', '') }
                $PrefetchRecs += [pscustomobject]@{ File = $f.Name; Exe = $exe.ToLowerInvariant(); ExePath = $p.ExePath; LastRun = $last; RunCount = $(if ($p.RunCount -ge 0) { $p.RunCount } else { $null }); PreviousRuns = @($p.LastRunsUtc | ForEach-Object { $_.ToLocalTime() }); FirstSeen = $f.CreationTime; Version = $p.Version; ParseError = $p.Error }
            } else {
                $PrefetchRecs += [pscustomobject]@{ File = $f.Name; Exe = ($f.BaseName -replace '-[0-9A-F]{8}$', '').ToLowerInvariant(); ExePath = $null; LastRun = $f.LastWriteTime; RunCount = $null; PreviousRuns = @(); FirstSeen = $f.CreationTime; Version = $null; ParseError = 'not parsed' }
            }
        }
        $Coverage['Prefetch'] = "$($PrefetchRecs.Count) files; $(@($PrefetchRecs | Where-Object { $_.ExePath }).Count) with full path"
    } catch { $Coverage['Prefetch'] = "skipped: $($_.Exception.Message)" }
    $Raw['Prefetch'] = $PrefetchRecs

    Step 'Reading UserAssist, BAM, PCA'
    $UA = @()
    try {
        foreach ($rv in (Read-UserAssistRaw)) {
                $data = $rv.Data
                if (-not ($data -is [byte[]]) -or $data.Length -lt 68) { continue }
                $name = ConvertFrom-Rot13 $rv.Name
                if ($name -like 'UEME_CTL*') { continue }
                $cnt = [BitConverter]::ToInt32($data, 4)
                $focusMs = [BitConverter]::ToUInt32($data, 12)
                $ft = [BitConverter]::ToInt64($data, 60)
                $last = $null; if ($ft -gt 0) { try { $last = [DateTime]::FromFileTimeUtc($ft).ToLocalTime() } catch { } }
                $resolved = Resolve-KnownFolderPath $name $FolderMap
                $target = $resolved
                if ($resolved -match '\.lnk$' -and (Test-Path -LiteralPath $resolved)) { $lt = Resolve-Lnk $resolved; if ($lt) { $target = $lt } }
                $UA += [pscustomobject]@{ Entry = $name; Target = $target; RunCount = $cnt; FocusMinutes = [Math]::Round($focusMs / 60000.0, 1); LastRun = $last; Kind = $(if ($rv.Guid -match 'CEBFF5CD') { 'Executable' } elseif ($rv.Guid -match 'F4E57C4B') { 'Shortcut' } else { $rv.Guid }) }
        }
        $Coverage['UserAssist'] = "$($UA.Count) entries"
    } catch { $Coverage['UserAssist'] = "skipped: $($_.Exception.Message)" }
    $Raw['UserAssist'] = $UA

    $BAM = @()
    $mySid = $null; try { $mySid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value } catch { }
    foreach ($rv in (Read-BamRaw)) {
        $data = $rv.Data
        if (-not ($data -is [byte[]]) -or $data.Length -lt 8) { continue }
        $ft = [BitConverter]::ToInt64($data, 0)
        if ($ft -le 0) { continue }
        $lr = $null; try { $lr = [DateTime]::FromFileTimeUtc($ft).ToLocalTime() } catch { continue }
        $BAM += [pscustomobject]@{ Sid = $rv.Sid; IsCurrentUser = ($rv.Sid -eq $mySid); Entry = $rv.Name; LastRun = $lr }
    }
    $Coverage['BAM'] = $(if ($BAM.Count) { "$($BAM.Count) entries (BAM keeps about a week)" } else { 'none readable (needs admin)' })
    $Raw['BAM'] = $BAM

    $PCA = @()
    $pcaFile = Join-Path $env:SystemRoot 'appcompat\pca\PcaAppLaunchDic.txt'
    try {
        foreach ($line in (Get-Content -LiteralPath $pcaFile -ErrorAction Stop)) {
            $ix = $line.LastIndexOf('|')
            if ($ix -lt 1) { continue }
            $p = $line.Substring(0, $ix); $ts = $line.Substring($ix + 1)
            $dt = $null
            try { $dt = [datetime]::SpecifyKind([datetime]::Parse($ts, [Globalization.CultureInfo]::InvariantCulture), 'Utc').ToLocalTime() } catch { }
            $PCA += [pscustomobject]@{ Path = $p; LastLaunch = $dt }
        }
        $Coverage['PcaAppLaunchDic'] = "$($PCA.Count) entries"
    } catch { $Coverage['PcaAppLaunchDic'] = "skipped: $($_.Exception.Message)" }
    $Raw['PcaLaunch'] = $PCA

    $PcaStore = @()
    try {
        $k = Get-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Compatibility Assistant\Store' -ErrorAction Stop
        $PcaStore = @($k.GetValueNames())
        $Coverage['CompatAssistantStore'] = "$($PcaStore.Count) paths (ever launched, no time)"
    } catch { $Coverage['CompatAssistantStore'] = 'none' }
    $Raw['CompatAssistantStore'] = $PcaStore

    Step 'Reading running processes'
    $Procs = @()
    try {
        foreach ($p in (Get-CimInstance Win32_Process -ErrorAction Stop)) {
            $start = $null; try { $start = $p.CreationDate } catch { }
            $Procs += [pscustomobject]@{ Name = $p.Name; Pid = $p.ProcessId; ParentPid = $p.ParentProcessId; Path = $p.ExecutablePath; Started = $start; WorkingSetMB = [Math]::Round($p.WorkingSetSize / 1MB, 1) }
        }
        $Coverage['Processes'] = "$($Procs.Count) processes, $(@($Procs | Where-Object { $_.Path }).Count) with path"
    } catch { $Coverage['Processes'] = "skipped: $($_.Exception.Message)" }
    $Raw['Processes'] = $Procs

    # -------------------------------------------------------------------- links: services, drivers, tasks, startup
    Step 'Reading services and drivers'
    $Svcs = @()
    $svcDeps = @{}
    try { foreach ($s in (Get-Service -ErrorAction SilentlyContinue)) { $svcDeps[$s.Name] = [pscustomobject]@{ DependsOn = @($s.ServicesDependedOn | ForEach-Object { $_.Name }); Dependents = @($s.DependentServices | ForEach-Object { $_.Name }) } } } catch { }
    try {
        foreach ($s in (Get-CimInstance Win32_Service -ErrorAction Stop)) {
            $exe = Get-ExeFromCommand $s.PathName
            $dll = $null
            if ($exe -match '(?i)\\svchost\.exe$') {
                try { $dll = (Get-ItemProperty -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$($s.Name)\Parameters" -ErrorAction Stop).ServiceDll } catch { }
                if ($dll) { $dll = [Environment]::ExpandEnvironmentVariables($dll) }
            }
            $d = $svcDeps[$s.Name]
            $Svcs += [pscustomobject]@{ Name = $s.Name; DisplayName = $s.DisplayName; Exe = $exe; ServiceDll = $dll; StartMode = $s.StartMode; DelayedAutoStart = $s.DelayedAutoStart; State = $s.State; Pid = $s.ProcessId; Account = $s.StartName; DependsOn = $(if ($d) { $d.DependsOn } else { @() }); Dependents = $(if ($d) { $d.Dependents } else { @() }) }
        }
        $Coverage['Services'] = "$($Svcs.Count)"
    } catch { $Coverage['Services'] = "skipped: $($_.Exception.Message)" }
    $Raw['Services'] = $Svcs

    $Drivers = @()
    try {
        foreach ($d in (Get-CimInstance Win32_SystemDriver -ErrorAction Stop)) {
            $Drivers += [pscustomobject]@{ Name = $d.Name; DisplayName = $d.DisplayName; Path = (Get-ExeFromCommand $d.PathName); StartMode = $d.StartMode; State = $d.State }
        }
    } catch { }
    $PnP = @()
    try {
        foreach ($d in (Get-CimInstance Win32_PnPSignedDriver -ErrorAction Stop)) {
            if (-not $d.DriverProviderName -or $d.DriverProviderName -eq 'Microsoft') { continue }
            $PnP += [pscustomobject]@{ Device = $d.DeviceName; Provider = $d.DriverProviderName; Manufacturer = $d.Manufacturer; Version = $d.DriverVersion; Inf = $d.InfName; Class = $d.DeviceClass }
        }
    } catch { }
    $Coverage['Drivers'] = "$($Drivers.Count) kernel drivers, $($PnP.Count) non-Microsoft PnP drivers"
    $Raw['KernelDrivers'] = $Drivers
    $Raw['PnPDrivers'] = $PnP

    Step 'Reading scheduled tasks'
    $Tasks = @()
    try {
        foreach ($t in (Get-ScheduledTask -ErrorAction Stop)) {
            $execs = @($t.Actions | Where-Object { $_.Execute } | ForEach-Object { [Environment]::ExpandEnvironmentVariables($_.Execute.Trim('"')) })
            $com = @($t.Actions | Where-Object { $_.ClassId } | ForEach-Object { $_.ClassId })
            $info = $null
            $isMsSystem = ($t.TaskPath -like '\Microsoft\Windows\*')
            if (-not $isMsSystem) { try { $info = Get-ScheduledTaskInfo -TaskName $t.TaskName -TaskPath $t.TaskPath -ErrorAction Stop } catch { } }
            $Tasks += [pscustomobject]@{ Path = "$($t.TaskPath)$($t.TaskName)"; State = [string]$t.State; Execute = $execs; ComHandler = $com; Author = $t.Author; LastRun = $(if ($info -and $info.LastRunTime -and $info.LastRunTime.Year -gt 2000) { $info.LastRunTime } else { $null }); NextRun = $(if ($info) { $info.NextRunTime } else { $null }); LastResult = $(if ($info) { $info.LastTaskResult } else { $null }); Triggers = @($t.Triggers | ForEach-Object { ($_.CimClass.CimClassName -replace '^MSFT_Task', '' -replace 'Trigger$', '') }) }
        }
        $Coverage['ScheduledTasks'] = "$($Tasks.Count)"
    } catch { $Coverage['ScheduledTasks'] = "skipped: $($_.Exception.Message)" }
    $Raw['ScheduledTasks'] = $Tasks

    Step 'Reading startup entries'
    $Startup = @()
    function Get-ApprovedState([string]$approvedKey, [string]$valueName) {
        try {
            $v = (Get-ItemProperty -LiteralPath $approvedKey -Name $valueName -ErrorAction Stop).$valueName
            if ($v -is [byte[]] -and $v.Length -gt 0) { if (($v[0] % 2) -eq 1) { return 'Disabled' } else { return 'Enabled' } }
        } catch { }
        'Enabled (no override)'
    }
    $runKeys = @(
        @{ K = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'; A = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' },
        @{ K = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'; A = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32' },
        @{ K = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'; A = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' },
        @{ K = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce'; A = $null },
        @{ K = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'; A = $null }
    )
    foreach ($rk in $runKeys) {
        try {
            $key = Get-Item -LiteralPath $rk.K -ErrorAction Stop
            foreach ($vn in $key.GetValueNames()) {
                if (-not $vn) { continue }
                $cmd = [string]$key.GetValue($vn)
                $Startup += [pscustomobject]@{ Name = $vn; Location = $rk.K; Command = $cmd; Exe = (Get-ExeFromCommand $cmd); State = $(if ($rk.A) { Get-ApprovedState $rk.A $vn } else { 'RunOnce' }) }
            }
        } catch { }
    }
    foreach ($sf in @(@{ D = [Environment]::GetFolderPath('Startup'); A = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' }, @{ D = [Environment]::GetFolderPath('CommonStartup'); A = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' })) {
        if (-not $sf.D -or -not (Test-Path $sf.D)) { continue }
        foreach ($f in (Get-ChildItem -LiteralPath $sf.D -Force -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'desktop.ini' })) {
            $tgt = if ($f.Extension -eq '.lnk') { Resolve-Lnk $f.FullName } else { $f.FullName }
            $Startup += [pscustomobject]@{ Name = $f.Name; Location = $sf.D; Command = $tgt; Exe = $tgt; State = (Get-ApprovedState $sf.A $f.Name) }
        }
    }
    foreach ($a in $Apps) { foreach ($st in $a.AppxStartupTasks) { $Startup += [pscustomobject]@{ Name = "$($a.Name)\$($st.TaskId)"; Location = 'AppX StartupTask'; Command = $st.Executable; Exe = $null; State = $st.State } } }
    $Coverage['StartupEntries'] = "$($Startup.Count)"
    $Raw['Startup'] = $Startup

    # -------------------------------------------------------------------- winget
    $Winget = @(); $wingetMode = 'skipped'
    if (-not $NoWinget) {
        Step 'Querying winget for installed and available versions'
        if (Get-Module -ListAvailable -Name Microsoft.WinGet.Client -ErrorAction SilentlyContinue) {
            try {
                Import-Module Microsoft.WinGet.Client -ErrorAction Stop
                foreach ($w in (Get-WinGetPackage -ErrorAction Stop)) {
                    $avail = $null; if ($w.IsUpdateAvailable -and $w.AvailableVersions) { $avail = @($w.AvailableVersions)[0] }
                    $Winget += [pscustomobject]@{ Name = $w.Name; Id = $w.Id; Version = $w.InstalledVersion; Available = $avail; Source = $w.Source; Truncated = $false }
                }
                $wingetMode = 'Microsoft.WinGet.Client'
            } catch { $script:Warnings.Add("Microsoft.WinGet.Client failed: $($_.Exception.Message); falling back to winget.exe") }
        }
        if (-not $Winget.Count) {
            $wg = Get-Command winget.exe -ErrorAction SilentlyContinue
            if ($wg) {
                try {
                    $psi = New-Object System.Diagnostics.ProcessStartInfo
                    $psi.FileName = $wg.Source
                    $psi.Arguments = 'list --disable-interactivity'
                    $psi.UseShellExecute = $false
                    $psi.RedirectStandardOutput = $true
                    $psi.RedirectStandardError = $true
                    $psi.RedirectStandardInput = $true
                    $psi.CreateNoWindow = $true
                    $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
                    $proc = [Diagnostics.Process]::Start($psi)
                    $proc.StandardInput.Close()
                    $outTask = $proc.StandardOutput.ReadToEndAsync()
                    $errTask = $proc.StandardError.ReadToEndAsync()
                    if (-not $proc.WaitForExit($WingetTimeoutSec * 1000)) {
                        $script:Warnings.Add("winget did not finish in $WingetTimeoutSec s; update data incomplete.")
                        try { $proc.Kill() } catch { }   # only the winget process this script started
                    }
                    $text = $outTask.Result
                    $Winget = @(ConvertFrom-WingetTable ($text -split "`n"))
                    $wingetMode = "winget.exe text (exit $($proc.ExitCode))"
                    if (-not $Winget.Count) { $script:Warnings.Add('winget returned no parsable table. First lines: ' + (($text -split "`n" | Select-Object -First 5) -join ' / ')) }
                } catch { $script:Warnings.Add("winget failed: $($_.Exception.Message)") }
            } else { $wingetMode = 'winget not found' }
        }
    }
    $Coverage['Winget'] = "$wingetMode; $($Winget.Count) rows; $(@($Winget | Where-Object { $_.Available }).Count) with an update"
    $Raw['Winget'] = $Winget

    # -------------------------------------------------------------------- attach evidence to apps
    Step 'Matching evidence to apps'
    foreach ($a in $Apps) {
        foreach ($p in 'PrefetchHits', 'UserAssistHits', 'BamHits', 'PcaHits', 'ProcHits', 'SvcHits', 'TaskHits', 'StartupHits', 'DriverHits', 'WingetHits', 'PcaStoreHits') {
            $a | Add-Member -NotePropertyName $p -NotePropertyValue (New-Object System.Collections.Generic.List[object]) -Force
        }
    }
    $Unmatched = [ordered]@{ Prefetch = @(); UserAssist = @(); BAM = @(); PcaLaunch = @(); Startup = @(); Processes = @() }

    # exe name -> apps (for prefetch entries without a path)
    $ExeIndex = @{}
    foreach ($a in $Apps) { foreach ($e in $a.ExeNames) { if (-not $ExeIndex.ContainsKey($e)) { $ExeIndex[$e] = New-Object System.Collections.Generic.List[object] }; if (-not $ExeIndex[$e].Contains($a)) { $ExeIndex[$e].Add($a) } } }

    foreach ($p in $PrefetchRecs) {
        $hit = $null; $how = $null
        if ($p.ExePath) { $hit = Find-AppByPath $p.ExePath; $how = 'path' }
        $targets = @()
        if ($hit) {
            $targets = @($hit)
        } elseif ($p.Exe -and $ExeIndex.ContainsKey($p.Exe)) {
            $targets = $ExeIndex[$p.Exe].ToArray()
            if ($targets.Count -gt 1) { $how = 'exe-name (shared by several apps)' } else { $how = 'exe-name' }
        }
        if ($targets.Count -eq 0) { $Unmatched.Prefetch += $p; continue }
        foreach ($t in $targets) { $t.PrefetchHits.Add([pscustomobject]@{ Exe = $p.Exe; LastRun = $p.LastRun; RunCount = $p.RunCount; Match = $how; Background = (Test-BackgroundExe $p.Exe) }) }
    }
    foreach ($u in $UA) {
        $hit = Find-AppByPfn $u.Target
        if (-not $hit -and $u.Target -match '^[a-zA-Z]:\\|^\\\\') { $hit = Find-AppByPath $u.Target }
        if ($hit) { $hit.UserAssistHits.Add($u) } else { $Unmatched.UserAssist += $u }
    }
    foreach ($b in $BAM) {
        $hit = $null
        if ($b.Entry -match '^\\Device\\|^[a-zA-Z]:\\') { $hit = Find-AppByPath $b.Entry } else { $hit = Find-AppByPfn $b.Entry }
        if ($hit) { $hit.BamHits.Add($b) } else { $Unmatched.BAM += $b }
    }
    foreach ($c in $PCA) { $hit = Find-AppByPath $c.Path; if ($hit) { $hit.PcaHits.Add($c) } else { $Unmatched.PcaLaunch += $c } }
    foreach ($c in $PcaStore) { $hit = Find-AppByPath $c; if ($hit) { $hit.PcaStoreHits.Add($c) } }
    foreach ($p in $Procs) {
        if (-not $p.Path) { continue }
        $hit = Find-AppByPath $p.Path
        if ($hit) { $hit.ProcHits.Add($p) } elseif ($p.Path -notmatch '(?i)^[a-z]:\\windows\\') { $Unmatched.Processes += $p }
    }
    foreach ($s in $Svcs) {
        $hit = $null
        if ($s.Exe) { $hit = Find-AppByPath $s.Exe }
        if (-not $hit -and $s.ServiceDll) { $hit = Find-AppByPath $s.ServiceDll }
        if ($hit) { $hit.SvcHits.Add($s) }
    }
    foreach ($d in $Drivers) { if ($d.Path) { $hit = Find-AppByPath $d.Path; if ($hit) { $hit.DriverHits.Add([pscustomobject]@{ Name = $d.Name; Kind = 'kernel'; State = $d.State; StartMode = $d.StartMode }) } } }
    foreach ($t in $Tasks) {
        $hit = $null
        foreach ($e in $t.Execute) { $hit = Find-AppByPath $e; if ($hit) { break } }
        if ($hit) { $hit.TaskHits.Add($t) }
    }
    foreach ($s in $Startup) {
        $hit = $null
        if ($s.Location -eq 'AppX StartupTask') { $hit = $Apps | Where-Object { $s.Name.StartsWith("$($_.Name)\") -and $_.Kind -like 'AppX*' } | Select-Object -First 1 }
        elseif ($s.Exe) { $hit = Find-AppByPath $s.Exe }
        if ($hit) { $hit.StartupHits.Add($s) } else { $Unmatched.Startup += $s }
    }
    # PnP drivers by provider name (inferred link)
    foreach ($a in $Apps) {
        $tok = Get-PublisherToken $a.Publisher
        if (-not $tok -or $a.Kind -ne 'Win32') { continue }
        if ($a.Name -notmatch '(?i)driver|chipset|serial io|gamepad|vigem|usb|audio|ethernet|graphics|nvidia|realtek|intel|virtualbox|tailscale|docker') { continue }
        foreach ($d in $PnP) { if ($d.Provider -and $d.Provider.ToLowerInvariant().Contains($tok)) { $a.DriverHits.Add([pscustomobject]@{ Name = $d.Device; Kind = "PnP ($($d.Class), inferred from provider '$($d.Provider)')"; State = $d.Version; StartMode = $d.Inf }) } }
    }
    # winget rows
    foreach ($w in $Winget) {
        $id = ($w.Id -replace '…$', '')
        $hit = $null
        if ($id -match '^ARP\\(Machine|User)\\(X64|X86|Arm64)\\(.+)$') {
            $kn = $Matches[3]
            $hit = $Apps | Where-Object { $_.KeyName -and ($_.KeyName -eq $kn -or ($w.Truncated -and $_.KeyName.StartsWith($kn))) } | Select-Object -First 1
        } elseif ($id -match '^MSIX\\(.+)$') {
            $pf = $Matches[1]
            $hit = $Apps | Where-Object { $_.PackageFullName -and $_.PackageFullName.StartsWith($pf) } | Select-Object -First 1
        }
        if (-not $hit) {
            $wn = ($w.Name -replace '…$', '').Trim()
            if ($wn.Length -ge 2) {
                $cands = @($Apps | Where-Object { $_.Name -and ($_.Name -eq $wn -or $_.Name.StartsWith($wn) -or ($_.FriendlyName -and $_.FriendlyName.StartsWith($wn))) })
                $hit = $cands | Where-Object { $_.Version -eq $w.Version } | Select-Object -First 1
                if (-not $hit) { $hit = $cands | Select-Object -First 1 }
            }
        }
        if ($hit) { $hit.WingetHits.Add($w) }
    }

    # Apps that share one install folder get the same folder-based evidence.
    $hitProps = 'PrefetchHits', 'UserAssistHits', 'BamHits', 'PcaHits', 'ProcHits', 'SvcHits', 'TaskHits', 'StartupHits', 'DriverHits', 'PcaStoreHits'
    foreach ($a in $Apps) {
        foreach ($sib in $a.FolderSiblings) {
            foreach ($hp in $hitProps) { foreach ($hitItem in $a.$hp) { if (-not $sib.$hp.Contains($hitItem)) { $sib.$hp.Add($hitItem) } } }
            $sib.StartMenuShortcuts += $a.StartMenuShortcuts
        }
    }

    # AppX reverse dependencies
    $byFull = @{}; foreach ($a in $Apps) { if ($a.PackageFullName) { $byFull[$a.PackageFullName] = $a } }
    foreach ($a in $Apps) { $a | Add-Member -NotePropertyName RequiredBy -NotePropertyValue (New-Object System.Collections.Generic.List[string]) -Force }
    foreach ($a in $Apps) {
        foreach ($d in $a.AppxDependencies) {
            if ($byFull.ContainsKey($d)) { $byFull[$d].RequiredBy.Add("$($a.Name) (AppX dependency)") }
            else {
                $fam = ($d -split '_')[0]
                $t = $Apps | Where-Object { $_.Kind -eq 'AppX-Framework' -and $_.Name -eq $fam } | Select-Object -First 1
                if ($t) { $t.RequiredBy.Add("$($a.Name) (AppX dependency)") }
            }
        }
    }
    # Runtime users: VC++ by import tables, .NET by runtimeconfig, WebView2 / Python / Node by markers
    $win32 = @($Apps | Where-Object { $_.Kind -eq 'Win32' })
    foreach ($a in $Apps) {
        foreach ($h in $a.ImportHints) {
            $parts = $h -split '\|'
            $pat = Get-RedistPatternForImport $parts[0] $parts[1]
            if (-not $pat) { continue }
            foreach ($r in ($win32 | Where-Object { $_.Name -match $pat })) { if ($r -ne $a -and -not $r.RequiredBy.Contains("$($a.Name) ($($parts[0]) $($parts[1]))")) { $r.RequiredBy.Add("$($a.Name) ($($parts[0]) $($parts[1]))") } }
        }
        foreach ($f in $a.DotNetFrameworks) {
            $pat = switch -Regex ($f) { '^Microsoft\.WindowsDesktop\.App' { 'Windows Desktop Runtime' } '^Microsoft\.AspNetCore' { 'ASP\.NET Core' } '^Microsoft\.NETCore\.App' { '\.NET( Core)? Runtime|Windows Desktop Runtime' } default { $null } }
            $maj = if ($f -match ' (\d+)\.') { $Matches[1] } else { $null }
            if ($pat) { foreach ($r in ($win32 | Where-Object { $_.Name -match $pat -and (-not $maj -or $_.Name -match "[ \-]$maj\.") })) { if ($r -ne $a) { $r.RequiredBy.Add("$($a.Name) ($f)") } } }
        }
        foreach ($m in $a.RuntimeMarkers) {
            if ($m -eq 'WebView2') { foreach ($r in ($Apps | Where-Object { $_.Name -match 'WebView2 Runtime|Win32WebViewHost' })) { if ($r -ne $a) { $r.RequiredBy.Add("$($a.Name) (WebView2)") } } }
        }
    }
    # Service-level dependents that belong to other apps
    $svcOwner = @{}; foreach ($a in $Apps) { foreach ($s in $a.SvcHits) { $svcOwner[$s.Name] = $a } }
    foreach ($a in $Apps) {
        foreach ($s in $a.SvcHits) {
            foreach ($dep in $s.Dependents) { $o = $svcOwner[$dep]; if ($o -and $o -ne $a) { $a.RequiredBy.Add("$($o.Name) (service $dep depends on $($s.Name))") } }
        }
    }

    # -------------------------------------------------------------------- build rows
    Step 'Building report rows'
    $Rows = New-Object System.Collections.Generic.List[object]
    $Detail = New-Object System.Collections.Generic.List[object]
    foreach ($a in $Apps) {
        $fgPf = @($a.PrefetchHits | Where-Object { -not $_.Background })
        $bgPf = @($a.PrefetchHits | Where-Object { $_.Background })
        $pfLast = ($fgPf | Sort-Object LastRun -Descending | Select-Object -First 1)
        $pfBgLast = ($bgPf | Sort-Object LastRun -Descending | Select-Object -First 1)
        $pfCount = ($fgPf | Measure-Object RunCount -Sum).Sum
        $uaLast = ($a.UserAssistHits | Where-Object { $_.LastRun } | Sort-Object LastRun -Descending | Select-Object -First 1)
        $uaCount = ($a.UserAssistHits | Measure-Object RunCount -Sum).Sum
        $uaFocus = ($a.UserAssistHits | Measure-Object FocusMinutes -Sum).Sum
        $bamFg = @($a.BamHits | Where-Object { -not (Test-BackgroundExe (Split-Path $_.Entry -Leaf)) })
        $bamLast = ($bamFg | Sort-Object LastRun -Descending | Select-Object -First 1)
        $pcaLast = ($a.PcaHits | Where-Object { $_.LastLaunch } | Sort-Object LastLaunch -Descending | Select-Object -First 1)
        $running = ($a.ProcHits.Count -gt 0)
        $oldestStart = ($a.ProcHits | Where-Object { $_.Started } | Sort-Object Started | Select-Object -First 1)
        $uptimeH = if ($oldestStart) { [Math]::Round(($Now - $oldestStart.Started).TotalHours, 1) } else { $null }

        $ev = @()
        if ($pfLast) { $ev += [pscustomobject]@{ T = $pfLast.LastRun; S = "Prefetch ($($pfLast.Exe))" } }
        if ($uaLast) { $ev += [pscustomobject]@{ T = $uaLast.LastRun; S = 'UserAssist' } }
        if ($bamLast) { $ev += [pscustomobject]@{ T = $bamLast.LastRun; S = 'BAM' } }
        if ($pcaLast) { $ev += [pscustomobject]@{ T = $pcaLast.LastLaunch; S = 'PCA launch log' } }
        $best = $ev | Where-Object { $_.T } | Sort-Object T -Descending | Select-Object -First 1
        $lastUsed = if ($best) { $best.T } else { $null }
        $anyAct = @($ev | ForEach-Object { $_.T }) + @($pfBgLast | ForEach-Object { $_.LastRun }) + @($a.TaskHits | Where-Object { $_.LastRun } | ForEach-Object { $_.LastRun }) | Where-Object { $_ } | Sort-Object -Descending | Select-Object -First 1

        $rtReason = Get-RuntimeReason $a.Name
        if (-not $rtReason -and $a.FriendlyName) { $rtReason = Get-RuntimeReason $a.FriendlyName }
        $protect = @()
        if ($a.IsFramework) { $protect += 'AppX framework package' }
        if ($a.SignatureKind -eq 'System') { $protect += 'Windows system package' }
        if ($a.NonRemovable) { $protect += 'marked non-removable' }
        if ($a.SystemComponent) { $protect += 'hidden system component' }
        if ($rtReason) { $protect += "shared runtime/driver: $rtReason" }
        if ($a.RequiredBy.Count -gt 0) { $protect += "required by $(@($a.RequiredBy | Select-Object -Unique).Count) other app(s)" }

        $updaters = @(@($a.SvcHits | Where-Object { $_.Name -match '(?i)update' -or $_.Exe -match '(?i)update' } | ForEach-Object { "service $($_.Name)" }) + @($a.TaskHits | Where-Object { $_.Path -match '(?i)update' -or ($_.Execute -join ' ') -match '(?i)update' } | ForEach-Object { "task $($_.Path)" }))
        $wgRow = $a.WingetHits | Select-Object -First 1

        $band = Get-UsageBand $lastUsed $running $Now
        $daysSince = if ($lastUsed) { [int][Math]::Floor(($Now - [datetime]$lastUsed).TotalDays) } else { $null }
        $autoStart = @($a.StartupHits | Where-Object { $_.State -match '^Enabled' }).Count + @($a.SvcHits | Where-Object { $_.StartMode -eq 'Auto' }).Count + @($a.TaskHits | Where-Object { $_.State -ne 'Disabled' -and ($_.Triggers -match 'Logon|Boot') }).Count

        $row = [pscustomobject][ordered]@{
            Name                 = $(if ($a.FriendlyName) { "$($a.FriendlyName) [$($a.Name)]" } else { $a.Name })
            Kind                 = $a.Kind
            Version              = $a.Version
            Publisher            = $a.Publisher
            Scope                = $a.Scope
            UsageBand            = $band
            LastUsed             = $(if ($lastUsed) { ([datetime]$lastUsed).ToString('yyyy-MM-dd HH:mm') } else { '' })
            DaysSinceLastUsed    = $daysSince
            LastUsedSource       = $(if ($best) { $best.S } else { '' })
            LastActivityAny      = $(if ($anyAct) { ([datetime]$anyAct).ToString('yyyy-MM-dd HH:mm') } else { '' })
            RunningNow           = $running
            ProcessCount         = $a.ProcHits.Count
            UptimeHours          = $uptimeH
            WorkingSetMB         = [Math]::Round(($a.ProcHits | Measure-Object WorkingSetMB -Sum).Sum, 1)
            PrefetchLastRun      = $(if ($pfLast) { ([datetime]$pfLast.LastRun).ToString('yyyy-MM-dd HH:mm') } else { '' })
            PrefetchRunCount     = $pfCount
            PrefetchBackgroundLastRun = $(if ($pfBgLast) { ([datetime]$pfBgLast.LastRun).ToString('yyyy-MM-dd HH:mm') + " ($($pfBgLast.Exe))" } else { '' })
            UserAssistLastRun    = $(if ($uaLast) { ([datetime]$uaLast.LastRun).ToString('yyyy-MM-dd HH:mm') } else { '' })
            UserAssistRunCount   = $uaCount
            UserAssistFocusMin   = $uaFocus
            BamLastRun           = $(if ($bamLast) { ([datetime]$bamLast.LastRun).ToString('yyyy-MM-dd HH:mm') } else { '' })
            PcaLastLaunch        = $(if ($pcaLast) { ([datetime]$pcaLast.LastLaunch).ToString('yyyy-MM-dd HH:mm') } else { '' })
            EverLaunchedPCA      = ($a.PcaStoreHits.Count -gt 0)
            StartMenuShortcuts   = $a.StartMenuShortcuts
            AutoStartCount       = $autoStart
            StartupEntries       = (@($a.StartupHits | ForEach-Object { "$($_.Name) [$($_.State)]" }) -join ' | ')
            Services             = (@($a.SvcHits | ForEach-Object { "$($_.Name) [$($_.StartMode)/$($_.State)]" }) -join ' | ')
            ServicesDependOn     = (@($a.SvcHits | ForEach-Object { $_.DependsOn } | Select-Object -Unique) -join ' | ')
            ScheduledTasks       = (@($a.TaskHits | ForEach-Object { "$($_.Path) [$($_.State); last $(if ($_.LastRun) { $_.LastRun.ToString('yyyy-MM-dd') } else { 'never/unknown' })]" }) -join ' | ')
            Drivers              = (@($a.DriverHits | Select-Object -First 12 | ForEach-Object { "$($_.Name) [$($_.Kind)]" }) -join ' | ')
            Updaters             = ($updaters -join ' | ')
            WingetId             = $(if ($wgRow) { $wgRow.Id } else { '' })
            WingetSource         = $(if ($wgRow) { $wgRow.Source } else { '' })
            UpdateAvailable      = $(if ($wgRow -and $wgRow.Available) { $true } elseif ($wgRow) { $false } else { $null })
            AvailableVersion     = $(if ($wgRow) { $wgRow.Available } else { '' })
            ProtectedReason      = ($protect -join '; ')
            RequiredBy           = (@($a.RequiredBy | Select-Object -Unique | Select-Object -First 25) -join ' | ')
            DependsOnRuntimes    = (@(@($a.ImportHints) + @($a.DotNetFrameworks) + @($a.RuntimeMarkers) + @($a.AppxDependencies | ForEach-Object { ($_ -split '_')[0] }) | Select-Object -Unique) -join ' | ')
            InstallDate          = $(if ($a.InstallDate) { ([datetime]$a.InstallDate).ToString('yyyy-MM-dd') } else { '' })
            InstallDateSource    = $a.InstallDateSource
            SizeMB               = $(if ($a.SizeBytes) { [Math]::Round($a.SizeBytes / 1MB, 1) } else { $null })
            SizeSource           = $a.SizeSource
            InstallLocation      = $(if ($a.InstallLocation) { $a.InstallLocation } else { ($a.Dirs -join ' | ') })
            Executables          = (@($a.ExeNames | Select-Object -First 15) -join ' | ')
            SharesFolderWith     = (@(@($a.FolderSiblings | ForEach-Object { $_.Name }) + @($Apps | Where-Object { $_.FolderSiblings.Contains($a) } | ForEach-Object { $_.Name })) -join ' | ')
            SystemComponent      = $a.SystemComponent
            SignatureKind        = $a.SignatureKind
            NonRemovable         = $a.NonRemovable
            InstalledForCurrentUser = $a.InstalledForCurrentUser
            HasUninstaller       = [bool]$a.UninstallString -or [bool]$a.PackageFullName
            Identifier           = $(if ($a.PackageFullName) { $a.PackageFullName } else { $a.RegistryKey })
        }
        $Rows.Add($row)
        $Detail.Add([pscustomobject]@{
            Row = $row
            Folders = $a.Dirs
            ManifestApps = $a.ManifestApps
            ManifestExtensions = $a.ManifestExtensions
            AppxDependencies = $a.AppxDependencies
            ImportHints = $a.ImportHints
            DotNetFrameworks = $a.DotNetFrameworks
            RuntimeMarkers = $a.RuntimeMarkers
            Prefetch = $a.PrefetchHits
            UserAssist = $a.UserAssistHits
            BAM = $a.BamHits
            PcaLaunch = $a.PcaHits
            Processes = $a.ProcHits
            Services = $a.SvcHits
            ScheduledTasks = $a.TaskHits
            Startup = $a.StartupHits
            Drivers = $a.DriverHits
            Winget = $a.WingetHits
            RequiredBy = @($a.RequiredBy | Select-Object -Unique)
            UninstallCommandPresent = [bool]$a.UninstallString
            ParentKeyName = $a.ParentKeyName
            ReleaseType = $a.ReleaseType
            WindowsInstaller = $a.WindowsInstaller
        })
    }

    # -------------------------------------------------------------------- write
    Step 'Writing reports'
    $base = Join-Path $OutputDir "AppInventory_$Stamp"
    $csvPath = "$base.csv"; $jsonPath = "$base.json"; $zipPath = "$base.zip"
    $Rows | Sort-Object Kind, Name | Export-Csv -LiteralPath $csvPath -NoTypeInformation -Encoding UTF8

    $os = $null; try { $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop } catch { }
    $meta = [ordered]@{
        Tool            = 'Get-AppInventory'
        ScriptVersion   = $script:ScriptVersion
        ScriptBuild     = $script:BuildStamp
        GeneratedLocal  = $Now.ToString('yyyy-MM-dd HH:mm:ss zzz')
        GeneratedUtc    = $NowUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
        Elevated        = $IsAdmin
        PowerShell      = $PSVersionTable.PSVersion.ToString()
        Edition         = $PSVersionTable.PSEdition
        OS              = $(if ($os) { "$($os.Caption) $($os.Version) build $($os.BuildNumber)" } else { [Environment]::OSVersion.VersionString })
        LastBoot        = $(if ($os) { $os.LastBootUpTime.ToString('yyyy-MM-dd HH:mm') } else { $null })
        DurationSeconds = [int]((Get-Date) - $t0).TotalSeconds
        Parameters      = [ordered]@{ NoFolderScan = [bool]$NoFolderScan; NoWinget = [bool]$NoWinget; MaxFilesPerApp = $MaxFilesPerApp }
        Notes           = @(
            'Read-only run: nothing on the system was changed.',
            'LastUsed is the newest of Prefetch (foreground exes), UserAssist, BAM and the PCA launch log. Background exes (updaters, uninstallers, crash handlers, services, helpers) count only toward LastActivityAny.',
            'Retention limits: Prefetch keeps about 1024 programs; BAM about 7 days; UserAssist only covers launches through Explorer/Start; PCA log covers Windows 11 Win32 launches.',
            'no-evidence means no record was found, not proof the app is unused. Services, drivers and frameworks are used without being launched.',
            'Drivers marked inferred are matched by provider name, not by file path.',
            'SRUM (System Resource Usage Monitor) is not read: its database is locked by Windows and needs a copy tool.'
        )
    }
    $report = [ordered]@{
        Meta      = $meta
        Coverage  = $Coverage
        Warnings  = @($script:Warnings)
        Apps      = $Detail
        Unmatched = $Unmatched
        Raw       = $Raw
    }
    $json = $report | ConvertTo-Json -Depth 7 -Compress
    # Windows PowerShell 5.1 writes dates as \/Date(ms)\/; rewrite them as ISO 8601 UTC.
    $json = [regex]::Replace($json, '\\/Date\((-?\d+)\)\\/', { param($m) [DateTimeOffset]::FromUnixTimeMilliseconds([long]$m.Groups[1].Value).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ') })
    [IO.File]::WriteAllText($jsonPath, $json, (New-Object Text.UTF8Encoding $false))
    try { Compress-Archive -LiteralPath $csvPath, $jsonPath -DestinationPath $zipPath -Force -ErrorAction Stop } catch { $zipPath = $null; $script:Warnings.Add("Zip failed: $($_.Exception.Message)") }

    # -------------------------------------------------------------------- summary
    $bands = $Rows | Group-Object UsageBand | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Count)" }
    Write-Host ''
    Write-Host 'Done. Nothing on this PC was changed.' -ForegroundColor Green
    Write-Host ("Apps: {0} ({1} Win32, {2} AppX, {3} AppX frameworks)" -f $Rows.Count, @($Rows | Where-Object Kind -eq 'Win32').Count, @($Rows | Where-Object Kind -eq 'AppX').Count, @($Rows | Where-Object Kind -eq 'AppX-Framework').Count)
    Write-Host ("Usage: {0}" -f ($bands -join ', '))
    Write-Host ("Protected (runtime, driver, system or required by others): {0}" -f @($Rows | Where-Object { $_.ProtectedReason }).Count)
    Write-Host ("Updates available via winget: {0}" -f @($Rows | Where-Object { $_.UpdateAvailable -eq $true }).Count)
    Write-Host ("Elevated: {0}   Time: {1}s" -f $IsAdmin, $meta.DurationSeconds)
    foreach ($w in $script:Warnings) { Write-Warning $w }
    Write-Host ''
    Write-Host "CSV : $csvPath"
    Write-Host "JSON: $jsonPath"
    if ($zipPath) { Write-Host "ZIP : $zipPath   <- upload this one" -ForegroundColor Yellow }
    [pscustomobject]@{ Csv = $csvPath; Json = $jsonPath; Zip = $zipPath }
}

if (-not $env:APPINV_NO_MAIN) { Invoke-AppInventory }
