# YSBASE Windows CLI Installer
# Usage (PowerShell):
#   irm https://github.com/needyamin/ysbase/releases/latest/download/install.ps1 | iex
#
# Optional environment overrides (useful when piping via iex):
#   $env:YSBASE_VERSION = "v1.8.0"
#   $env:YSBASE_INSTALL_DIR = "$env:LOCALAPPDATA\YSBASE"
#   $env:YSBASE_NO_MODIFY_PATH = "1"

[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$InstallDir = "",
    [switch]$NoModifyPath
)

$ErrorActionPreference = "Stop"

# Ensure TLS 1.2+ on Windows PowerShell 5.1.
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
}

$Repo = "needyamin/ysbase"

if ([string]::IsNullOrWhiteSpace($Version)) {
    if (-not [string]::IsNullOrWhiteSpace($env:YSBASE_VERSION)) {
        $Version = $env:YSBASE_VERSION
    } else {
        $Version = "latest"
    }
}

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    if (-not [string]::IsNullOrWhiteSpace($env:YSBASE_INSTALL_DIR)) {
        $InstallDir = $env:YSBASE_INSTALL_DIR
    } else {
        $InstallDir = Join-Path $env:LOCALAPPDATA "YSBASE"
    }
}

$skipPath = $NoModifyPath.IsPresent -or ($env:YSBASE_NO_MODIFY_PATH -eq "1")

function Resolve-LatestTag {
    $headers = @{ "User-Agent" = "ysbase-installer" }
    try {
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers $headers -TimeoutSec 30
        if ($release -and $release.tag_name) {
            return [string]$release.tag_name
        }
    } catch {
        # Fallback to releases/latest HTTP redirect (avoids unauthenticated API rate limits).
    }

    $req = [System.Net.HttpWebRequest]::Create("https://github.com/$Repo/releases/latest")
    $req.Method = "HEAD"
    $req.AllowAutoRedirect = $false
    $req.UserAgent = "ysbase-installer"
    $req.Timeout = 30000
    $resp = $req.GetResponse()
    try {
        $loc = $resp.Headers["Location"]
        if (-not $loc) {
            throw "Could not resolve latest release tag from GitHub redirect."
        }
        return ($loc.TrimEnd("/") -split "/")[-1]
    } finally {
        $resp.Close()
    }
}

function Add-UserPathEntry {
    param([Parameter(Mandatory = $true)][string]$BinDir)

    $target = $BinDir.Trim().TrimEnd("\")
    $regKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
    if ($null -eq $regKey) {
        throw "Failed to open HKCU\Environment for writing."
    }

    try {
        $rawPath = $regKey.GetValue(
            "Path",
            "",
            [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
        )
        if ($null -eq $rawPath) { $rawPath = "" }

        $entries = New-Object System.Collections.Generic.List[string]
        $seen = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)

        foreach ($part in ($rawPath -split ";")) {
            $trimmed = $part.Trim()
            if ([string]::IsNullOrWhiteSpace($trimmed)) { continue }
            $norm = $trimmed.TrimEnd("\")
            if ($seen.Add($norm)) {
                $entries.Add($trimmed)
            }
        }

        if ($seen.Add($target)) {
            $entries.Add($target)
            $regKey.SetValue("Path", ($entries -join ";"), [Microsoft.Win32.RegistryValueKind]::ExpandString)
            $pathChanged = $true
        } else {
            $pathChanged = $false
        }
    } finally {
        $regKey.Close()
    }

    if ($pathChanged) {
        try {
            Add-Type -Namespace Win32 -Name PathNotify -MemberDefinition @'
[DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Auto)]
public static extern IntPtr SendMessageTimeout(
    IntPtr hWnd,
    uint Msg,
    UIntPtr wParam,
    string lParam,
    uint fuFlags,
    uint uTimeout,
    out UIntPtr lpdwResult
);
'@
            [UIntPtr]$res = [UIntPtr]::Zero
            [void][Win32.PathNotify]::SendMessageTimeout(
                [IntPtr]0xffff,
                0x001A,
                [UIntPtr]::Zero,
                "Environment",
                2,
                5000,
                [ref]$res
            )
        } catch {
            # Non-fatal; new terminals still pick up HKCU\Environment.
        }
    }

    # Always ensure the current PowerShell session can invoke ysbased immediately.
    $sessionParts = ($env:PATH -split ";") | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    $hasInSession = $false
    foreach ($sp in $sessionParts) {
        if ($sp.Trim().TrimEnd("\").Equals($target, [System.StringComparison]::OrdinalIgnoreCase)) {
            $hasInSession = $true
            break
        }
    }
    if (-not $hasInSession) {
        $env:PATH = "$target;$env:PATH"
    }
}

if (-not [System.Environment]::Is64BitOperatingSystem) {
    throw "YSBASE requires 64-bit Windows (x64)."
}

if ($Version -eq "latest") {
    $tag = Resolve-LatestTag
} elseif ($Version.StartsWith("v")) {
    $tag = $Version
} else {
    $tag = "v$Version"
}

$cleanVersion = $tag.TrimStart("v")
$archiveName = "ysbase-$cleanVersion-windows-x64.zip"
$baseUrl = "https://github.com/$Repo/releases/download/$tag"
$archiveUrl = "$baseUrl/$archiveName"
$sumsUrl = "$baseUrl/SHA256SUMS.txt"

$tempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("ysbase-install-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tempDir | Out-Null

try {
    $archivePath = Join-Path $tempDir $archiveName
    $sumsPath = Join-Path $tempDir "SHA256SUMS.txt"
    $extractDir = Join-Path $tempDir "extract"

    Write-Host "Downloading YSBASE $tag ($archiveName)..."
    Invoke-WebRequest -Uri $archiveUrl -OutFile $archivePath -UseBasicParsing
    Invoke-WebRequest -Uri $sumsUrl -OutFile $sumsPath -UseBasicParsing

    $expectedHash = $null
    foreach ($line in (Get-Content -Path $sumsPath)) {
        if ($line -match "^([0-9a-fA-F]{64})\s+\*?(.+)$") {
            $fileName = $Matches[2].Trim()
            if ($fileName -eq $archiveName) {
                $expectedHash = $Matches[1].ToLowerInvariant()
                break
            }
        }
    }
    if (-not $expectedHash) {
        throw "Checksum entry for '$archiveName' not found in SHA256SUMS.txt."
    }

    $actualHash = (Get-FileHash -Path $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $expectedHash) {
        throw "SHA-256 checksum mismatch for $archiveName (expected $expectedHash, got $actualHash)."
    }
    Write-Host "SHA-256 verified."

    Expand-Archive -Path $archivePath -DestinationPath $extractDir -Force

    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Copy-Item -Path (Join-Path $extractDir "*") -Destination $InstallDir -Recurse -Force

    $binDir = Join-Path $InstallDir "bin"
    if (-not $skipPath) {
        Add-UserPathEntry -BinDir $binDir
    }

    $ysbasedExe = Join-Path $binDir "ysbased.exe"
    if (-not (Test-Path $ysbasedExe)) {
        throw "Installation incomplete: $ysbasedExe not found after extracting archive."
    }

    Write-Host ""
    Write-Host "Installed YSBASE $tag to $InstallDir"
    & $ysbasedExe version
    Write-Host ""
    Write-Host "Quick start:"
    Write-Host "  ysbase-control                  # GUI: start/stop the engine from your browser"
    Write-Host "  ysbased serve --data-dir `"$HOME\ysbase-data`" --allow-plaintext-loopback"
    Write-Host "  psql -h 127.0.0.1 -p 5432 -U ysbase"
    Write-Host "  ysbase-console"
    if ($skipPath) {
        Write-Host ""
        Write-Host "Note: PATH was not modified. Add '$binDir' to your PATH to run ysbased directly."
    } else {
        Write-Host ""
        Write-Host "Open a new terminal (or continue in this session) to run 'ysbased'."
    }
} finally {
    if (Test-Path $tempDir) {
        Remove-Item -Path $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
