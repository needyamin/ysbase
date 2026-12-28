# Updates Machine or User PATH in the Windows registry without expanding %VAR%
# tokens or truncating values longer than 1024 characters, then broadcasts
# WM_SETTINGCHANGE so newly opened shells pick up the change immediately.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("add", "remove")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [string]$Dir,

    [ValidateSet("Machine", "User")]
    [string]$Scope = "Machine"
)

$ErrorActionPreference = "Stop"

$targetDir = $Dir.Trim().TrimEnd("\")
if ([string]::IsNullOrWhiteSpace($targetDir)) {
    throw "Directory path cannot be empty."
}

if ($Scope -eq "Machine") {
    $regKey = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey(
        "SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        $true
    )
} else {
    $regKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey(
        "Environment",
        $true
    )
}

if ($null -eq $regKey) {
    throw "Failed to open $Scope environment registry key for writing."
}

try {
    $rawPath = $regKey.GetValue(
        "Path",
        "",
        [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
    )
    if ($null -eq $rawPath) {
        $rawPath = ""
    }

    $entries = New-Object System.Collections.Generic.List[string]
    $seen = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)

    foreach ($part in ($rawPath -split ";")) {
        $trimmed = $part.Trim()
        if ([string]::IsNullOrWhiteSpace($trimmed)) {
            continue
        }
        $normalized = $trimmed.TrimEnd("\")
        if ($normalized.Equals($targetDir, [System.StringComparison]::OrdinalIgnoreCase)) {
            continue
        }
        if ($seen.Add($normalized)) {
            $entries.Add($trimmed)
        }
    }

    if ($Action -eq "add") {
        $entries.Add($targetDir)
    }

    $newPath = ($entries -join ";")
    $regKey.SetValue("Path", $newPath, [Microsoft.Win32.RegistryValueKind]::ExpandString)
} finally {
    $regKey.Close()
}

# Broadcast WM_SETTINGCHANGE so Explorer and new terminals refresh PATH.
try {
    Add-Type -Namespace Win32 -Name NativeMethods -MemberDefinition @'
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
    [UIntPtr]$result = [UIntPtr]::Zero
    [void][Win32.NativeMethods]::SendMessageTimeout(
        [IntPtr]0xffff,
        0x001A,
        [UIntPtr]::Zero,
        "Environment",
        2,
        5000,
        [ref]$result
    )
} catch {
    # Non-fatal in locked-down headless environments; new logons still see PATH.
}
