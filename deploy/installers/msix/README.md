# YSBASE — Microsoft Store MSIX Packaging

This directory contains the Microsoft Store MSIX manifest template (`AppxManifest.xml.in`), Store tile/logo assets (`Assets/`), and packager (`build-msix.ps1`) for **YSBASE**.

## Microsoft Partner Center Product Identity

| Field | Value | Override Env / Parameter |
| :--- | :--- | :--- |
| `Package/Identity/Name` | `ANSNEWTECH.YSBASE` | `MSIX_IDENTITY_NAME` / `-IdentityName` |
| `Package/Identity/Publisher` | `CN=087A9974-75CB-44FC-B893-8D3999E5E5E5` | `MSIX_PUBLISHER` / `-Publisher` |
| `PublisherDisplayName` | `ANSNEW TECH.` | `MSIX_PUBLISHER_DISPLAY_NAME` / `-PublisherDisplayName` |
| Package Family Name (PFN) | `ANSNEWTECH.YSBASE_7gnedkmjvvvj0` | Assigned by Partner Center |
| Package SID | `S-1-15-2-752251937-2032446807-1618278342-1503438646-1036464818-1800577296-332194079` | Assigned by Partner Center |
| Store ID | `9MV0WR2HPVSB` | Assigned by Partner Center |
| Version | `<X.Y.Z>.0` (e.g. `1.8.0.0`) | Derived automatically from tag |

## What the `.msix` Contains

Three `<Application>` entries (Store maximum is 8), each exposing a `windows.appExecutionAlias` so Windows puts the CLI tools on `PATH` automatically under `%LOCALAPPDATA%\Microsoft\WindowsApps`:

- `bin\ysbased.exe` — **YSBASE Server CLI (`ysbased`)**
- `bin\ysbase-control.exe` — **YSBASE Control Panel** (the single GUI; starts the engine and opens the Web GUI)
- `bin\ysbase-console.exe` — **YSBASE Web GUI (`ysbase-console`, phpMyAdmin-style)**
- `docs\dev.html`, `README.md`, and the 6 required Store PNG tiles under `Assets\`

## Submitting to Microsoft Partner Center

1. Download `ysbase-<version>-windows-x64.msix` from the GitHub Release assets (built by `.github/workflows/release.yml` using Windows SDK `makeappx.exe`).
2. Upload the unsigned `.msix` directly to **Partner Center → Submissions → Packages**. Microsoft Store signs the package automatically upon certification.
3. Because this package declares `runFullTrust`, include a brief certification note stating that YSBASE is a local/distributed database server (`ysbased`), control panel (`ysbase-control`), and web admin console (`ysbase-console`).

## Local Packaging & Sideload Testing (Optional)

```powershell
# Build MSIX from staged binaries
.\deploy\installers\msix\build-msix.ps1 `
  -Version 1.8.0 `
  -StageDir .\dist\win-stage `
  -OutFile .\build\ysbase-1.8.0-windows-x64.msix

# Optional local sideload (Store packages are left unsigned in CI)
signtool sign /fd SHA256 /f MyDevCert.pfx /p <password> .\build\ysbase-1.8.0-windows-x64.msix
```
