function Get-ResumeCanonicalPath([string]$Path) {
    $current = [System.IO.Path]::GetFullPath($Path)
    for ($links = 0; $links -lt 40; $links++) {
        $root = [System.IO.Path]::GetPathRoot($current)
        $rest = $current.Substring($root.Length)
        $parts = @($rest -split '[\\/]' | Where-Object { $_ -ne '' })
        $walk = $root
        $restart = $false
        for ($i = 0; $i -lt $parts.Count; $i++) {
            $walk = [System.IO.Path]::Combine($walk, $parts[$i])
            $item = Get-Item -LiteralPath $walk -Force -ErrorAction SilentlyContinue
            if ($null -eq $item) { continue }
            if ($item.LinkType -eq 'SymbolicLink' -or $item.LinkType -eq 'Junction') {
                $target = @($item.Target)[0]
                if (-not $target) { continue }
                $target = [string]$target
                if (-not [System.IO.Path]::IsPathRooted($target)) {
                    $target = [System.IO.Path]::Combine([System.IO.Path]::GetDirectoryName($walk), $target)
                }
                for ($j = $i + 1; $j -lt $parts.Count; $j++) {
                    $target = [System.IO.Path]::Combine($target, $parts[$j])
                }
                $current = [System.IO.Path]::GetFullPath($target)
                $restart = $true
                break
            }
        }
        if (-not $restart) { return $current }
    }
    return $current
}

function Get-ResumeFileIdentity([string]$Path) {
    if (-not [System.IO.File]::Exists($Path)) { return $null }
    if ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT) {
        if (-not ('ResumeFileIdentity' -as [type])) {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class ResumeFileIdentity {
    [StructLayout(LayoutKind.Sequential)]
    private struct Info {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
        public uint VolumeSerialNumber;
        public uint FileSizeHigh;
        public uint FileSizeLow;
        public uint NumberOfLinks;
        public uint FileIndexHigh;
        public uint FileIndexLow;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string name, uint access, uint share,
        IntPtr security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out Info info);

    public static string Get(string path) {
        using (SafeFileHandle h = CreateFile(path, 0, 7, IntPtr.Zero, 3, 0, IntPtr.Zero)) {
            Info info;
            if (h.IsInvalid || !GetFileInformationByHandle(h, out info)) return null;
            return info.VolumeSerialNumber.ToString() + ":" +
                   info.FileIndexHigh.ToString() + ":" + info.FileIndexLow.ToString();
        }
    }
}
'@
        }
        return [ResumeFileIdentity]::Get($Path)
    }
    $stat = Get-Command stat -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($stat) {
        $id = & $stat.Source -c '%d:%i' -- $Path 2>$null
        if ($LASTEXITCODE -eq 0 -and $id) { return [string]$id }
    }
    return $null
}

function Test-ResumeSameFile([string]$First, [string]$Second) {
    $a = Get-ResumeCanonicalPath $First
    $b = Get-ResumeCanonicalPath $Second
    $comparison = [System.StringComparison]::Ordinal
    if ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT) {
        $comparison = [System.StringComparison]::OrdinalIgnoreCase
    }
    if ([string]::Equals($a, $b, $comparison)) { return $true }
    $firstId = Get-ResumeFileIdentity $a
    $secondId = Get-ResumeFileIdentity $b
    return ($null -ne $firstId -and $null -ne $secondId -and $firstId -eq $secondId)
}

function Assert-ResumeDistinctOutput([string]$InputPath, [string[]]$OutputPaths) {
    foreach ($output in $OutputPaths) {
        if ($output -and (Test-ResumeSameFile $InputPath $output)) {
            throw "FAIL Output path refers to the same file as the input; refusing to overwrite: $output (input: $InputPath). Choose another output path."
        }
    }
}
