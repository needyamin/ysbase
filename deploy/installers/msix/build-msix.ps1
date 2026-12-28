# Builds an unsigned Microsoft Store MSIX package for YSBASE using Windows SDK makeappx.exe.
# Microsoft Partner Center signs the .msix automatically upon Store submission.

[CmdletBinding()]
param(
    [string]$Version = "1.8.0",
    [string]$MsixVersion = "",
    [Parameter(Mandatory = $true)]
    [string]$StageDir,
    [Parameter(Mandatory = $true)]
    [string]$OutFile,
    [string]$IdentityName = "ANSNEWTECH.YSBASE",
    [string]$Publisher = "CN=087A9974-75CB-44FC-B893-8D3999E5E5E5",
    [string]$PublisherDisplayName = "ANSNEW TECH.",
    [ValidateSet("x64", "arm64")]
    [string]$Arch = "x64"
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Find-MakeAppx {
    param([string]$TargetArch)
    $cmd = Get-Command makeappx.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $kitsRoot = "C:\Program Files (x86)\Windows Kits\10\bin"
    if (Test-Path $kitsRoot) {
        $candidates = Get-ChildItem -Path $kitsRoot -Directory -Filter "10.*" |
            Sort-Object {
                $parts = $_.Name.Split(".") | ForEach-Object { [int]$_ }
                [version]("{0}.{1}.{2}.{3}" -f $parts[0], $parts[1], $parts[2], $parts[3])
            } -Descending |
            ForEach-Object { Join-Path $_.FullName "$TargetArch\makeappx.exe" } |
            Where-Object { Test-Path $_ }
        if ($candidates) {
            return ($candidates | Select-Object -First 1)
        }
    }
    throw "makeappx.exe not found. Install the Windows 10/11 SDK."
}

function ConvertTo-MsixVersion {
    param([string]$RawVersion)
    $core = ($RawVersion.TrimStart("v") -split "-")[0]
    $nums = @([regex]::Matches($core, "\d+") | ForEach-Object { [int]$_.Value })
    while ($nums.Count -lt 3) { $nums += 0 }
    # Microsoft Store requires the 4th revision component to be 0.
    return "{0}.{1}.{2}.0" -f $nums[0], $nums[1], $nums[2]
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$templatePath = Join-Path $scriptDir "AppxManifest.xml.in"
$assetsSrcDir = Join-Path $scriptDir "Assets"

if (-not (Test-Path $templatePath)) { throw "Missing manifest template: $templatePath" }
if (-not (Test-Path $assetsSrcDir)) { throw "Missing Assets directory: $assetsSrcDir" }

if ([string]::IsNullOrWhiteSpace($MsixVersion)) {
    $MsixVersion = ConvertTo-MsixVersion -RawVersion $Version
}

$resolvedStage = (Resolve-Path $StageDir).Path
foreach ($req in @(
    "bin\ysbased.exe",
    "bin\ysbase-console.exe",
    "bin\ysbase-console-desktop.exe",
    "docs\dev.html",
    "README.md"
)) {
    $p = Join-Path $resolvedStage $req
    if (-not (Test-Path $p)) {
        throw "Required staged file missing: $p"
    }
}

$requiredAssets = @(
    "StoreLogo.png",
    "Square44x44Logo.png",
    "Square71x71Logo.png",
    "Square150x150Logo.png",
    "Square310x310Logo.png",
    "Wide310x150Logo.png"
)
foreach ($a in $requiredAssets) {
    if (-not (Test-Path (Join-Path $assetsSrcDir $a))) {
        throw "Required Store asset missing: $(Join-Path $assetsSrcDir $a)"
    }
}

$makeappx = Find-MakeAppx -TargetArch $Arch
Write-Host "Using makeappx: $makeappx"

$msixStage = Join-Path ([System.IO.Path]::GetTempPath()) ("ysbase-msix-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path (Join-Path $msixStage "bin"), (Join-Path $msixStage "docs"), (Join-Path $msixStage "Assets") | Out-Null

try {
    Copy-Item -Force (Join-Path $resolvedStage "bin\ysbased.exe") (Join-Path $msixStage "bin\ysbased.exe")
    Copy-Item -Force (Join-Path $resolvedStage "bin\ysbase-console.exe") (Join-Path $msixStage "bin\ysbase-console.exe")
    Copy-Item -Force (Join-Path $resolvedStage "bin\ysbase-console-desktop.exe") (Join-Path $msixStage "bin\ysbase-console-desktop.exe")
    Copy-Item -Force (Join-Path $resolvedStage "docs\dev.html") (Join-Path $msixStage "docs\dev.html")
    Copy-Item -Force (Join-Path $resolvedStage "README.md") (Join-Path $msixStage "README.md")
    Copy-Item -Force (Join-Path $assetsSrcDir "*.png") (Join-Path $msixStage "Assets\")

    $esc = { param([string]$s) [System.Security.SecurityElement]::Escape($s) }
    $manifest = [System.IO.File]::ReadAllText($templatePath, [System.Text.UTF8Encoding]::new($false))
    $manifest = $manifest.Replace("@MSIX_IDENTITY_NAME@", (& $esc $IdentityName))
    $manifest = $manifest.Replace("@MSIX_PUBLISHER@", (& $esc $Publisher))
    $manifest = $manifest.Replace("@MSIX_PUBLISHER_DISPLAY@", (& $esc $PublisherDisplayName))
    $manifest = $manifest.Replace("@MSIX_VERSION@", (& $esc $MsixVersion))
    $manifest = $manifest.Replace("@MSIX_ARCH@", (& $esc $Arch))

    $manifestOut = Join-Path $msixStage "AppxManifest.xml"
    [System.IO.File]::WriteAllText($manifestOut, $manifest, [System.Text.UTF8Encoding]::new($false))

    # Validate XML structure, Identity fields, Store 8-app cap, and referenced files.
    [xml]$xml = [System.IO.File]::ReadAllText($manifestOut, [System.Text.UTF8Encoding]::new($false))
    $idNode = $xml.Package.Identity
    if ($idNode.Name -ne $IdentityName) { throw "Identity Name mismatch: $($idNode.Name)" }
    if ($idNode.Publisher -ne $Publisher) { throw "Identity Publisher mismatch: $($idNode.Publisher)" }
    if ($idNode.Version -ne $MsixVersion) { throw "Identity Version mismatch: $($idNode.Version)" }
    if ($idNode.ProcessorArchitecture -ne $Arch) { throw "Identity Arch mismatch: $($idNode.ProcessorArchitecture)" }
    if ($xml.Package.Properties.PublisherDisplayName -ne $PublisherDisplayName) {
        throw "PublisherDisplayName mismatch: $($xml.Package.Properties.PublisherDisplayName)"
    }

    $apps = @($xml.Package.Applications.Application)
    if ($apps.Count -gt 8 -or $apps.Count -lt 1) {
        throw "Invalid <Application> count ($($apps.Count)); Microsoft Store requires 1..8."
    }
    foreach ($app in $apps) {
        $exePath = Join-Path $msixStage $app.Executable
        if (-not (Test-Path $exePath)) {
            throw "Manifest Executable missing from stage: $($app.Executable)"
        }
    }
    Write-Host "MSIX manifest validated: Identity=$IdentityName Version=$MsixVersion Arch=$Arch Apps=$($apps.Count)/8"

    $outDir = Split-Path -Parent $OutFile
    if (-not [string]::IsNullOrWhiteSpace($outDir)) {
        New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    }
    $resolvedOut = [System.IO.Path]::GetFullPath($OutFile)

    & $makeappx pack /o /v /d $msixStage /p $resolvedOut
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $resolvedOut)) {
        throw "makeappx pack failed with exit code $LASTEXITCODE"
    }

    $item = Get-Item $resolvedOut
    if ($item.Length -lt 10MB) {
        throw "MSIX package is unexpectedly small ($($item.Length) bytes); binaries may be missing."
    }

    # Verify archive entries inside the built .msix package.
    $zip = [System.IO.Compression.ZipFile]::OpenRead($resolvedOut)
    try {
        $entries = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($e in $zip.Entries) { [void]$entries.Add($e.FullName.Replace("\", "/")) }
        foreach ($mustHave in @(
            "AppxManifest.xml",
            "bin/ysbased.exe",
            "bin/ysbase-console.exe",
            "bin/ysbase-console-desktop.exe",
            "Assets/StoreLogo.png",
            "Assets/Square44x44Logo.png",
            "Assets/Square71x71Logo.png",
            "Assets/Square150x150Logo.png",
            "Assets/Square310x310Logo.png",
            "Assets/Wide310x150Logo.png"
        )) {
            if (-not $entries.Contains($mustHave)) {
                throw "MSIX verification failed: missing entry '$mustHave'"
            }
        }
    } finally {
        $zip.Dispose()
    }

    Write-Host ("MSIX_BUILD_OK {0} ({1:N1} MB, Identity={2}, Version={3}, Arch={4})" -f $item.Name, ($item.Length / 1MB), $IdentityName, $MsixVersion, $Arch)
} finally {
    if (Test-Path $msixStage) {
        Remove-Item -Path $msixStage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
