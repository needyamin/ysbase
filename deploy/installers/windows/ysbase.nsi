; YSBASE Windows Graphical Installer (NSIS 3.x, zero external plugins)
;
; Build example (run from repo root):
;   makensis /DVERSION=1.8.0 /DVI_VERSION=1.8.0.0 ^
;     /DSTAGE_DIR=%CD%\dist\win-stage /DROOT_DIR=%CD% ^
;     /DOUT_FILE=%CD%\dist\ysbase-1.8.0-windows-x64-setup.exe ^
;     deploy\installers\windows\ysbase.nsi

Unicode True
SetCompressor /SOLID lzma

!ifndef VERSION
  !define VERSION "1.8.0"
!endif
!ifndef VI_VERSION
  !define VI_VERSION "1.8.0.0"
!endif
!ifndef ROOT_DIR
  !define ROOT_DIR "..\..\.."
!endif
!ifndef STAGE_DIR
  !define STAGE_DIR "${ROOT_DIR}\dist\win-stage"
!endif
!ifndef OUT_FILE
  !define OUT_FILE "${ROOT_DIR}\dist\ysbase-${VERSION}-windows-x64-setup.exe"
!endif

!define APP_NAME "YSBASE"
!define APP_PUBLISHER "YSBASE Project"
!define APP_URL "https://github.com/needyamin/ysbase"
!define REG_APP_KEY "Software\YSBASE"
!define REG_UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\YSBASE"

Name "${APP_NAME} ${VERSION}"
OutFile "${OUT_FILE}"
InstallDir "$PROGRAMFILES64\YSBASE"
InstallDirRegKey HKLM "${REG_APP_KEY}" "InstallDir"
RequestExecutionLevel admin
ShowInstDetails show
ShowUnInstDetails show

; Version metadata
VIProductVersion "${VI_VERSION}"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey "FileDescription" "YSBASE Distributed Database Installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "${APP_PUBLISHER}"

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

; Branding
!define MUI_ICON "${ROOT_DIR}\assets\ysbase.ico"
!define MUI_UNICON "${ROOT_DIR}\assets\ysbase.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_SMALLDESC

; Installer pages
!define MUI_WELCOMEPAGE_TITLE "Welcome to ${APP_NAME} ${VERSION} Setup"
!define MUI_WELCOMEPAGE_TEXT "This wizard will install ${APP_NAME}, a PostgreSQL-compatible distributed database with built-in Redis/RESP support and YSBASE Studio, on your computer.$\r$\n$\r$\nClick Next to continue."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES

!define MUI_FINISHPAGE_TITLE "${APP_NAME} ${VERSION} Installed"
!define MUI_FINISHPAGE_TEXT "YSBASE has been installed on your computer.$\r$\n$\r$\nStart a local server from any new terminal:$\r$\n  ysbased serve --data-dir %USERPROFILE%\ysbase-data --allow-plaintext-loopback"
!define MUI_FINISHPAGE_RUN "$INSTDIR\bin\ysbase-console-desktop.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Launch YSBASE Studio Desktop"
!define MUI_FINISHPAGE_RUN_FUNCTION "LaunchDesktopIfPresent"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\docs\dev.html"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Open Developer Guide"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!insertmacro MUI_PAGE_FINISH

; Uninstaller pages
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetRegView 64
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP|MB_OK "YSBASE requires 64-bit Windows (x64)."
    Abort
  ${EndIf}
FunctionEnd

Function un.onInit
  SetRegView 64
FunctionEnd

Function LaunchDesktopIfPresent
  IfFileExists "$INSTDIR\bin\ysbase-console-desktop.exe" 0 +2
    Exec '"$INSTDIR\bin\ysbase-console-desktop.exe"'
FunctionEnd

Section "YSBASE Core Server & CLI (Required)" SecCore
  SectionIn RO
  SetRegView 64

  SetOutPath "$INSTDIR\bin"
  File "${STAGE_DIR}\bin\ysbased.exe"
  File "${STAGE_DIR}\bin\ysbase-console.exe"

  SetOutPath "$INSTDIR\docs"
  File "${STAGE_DIR}\docs\dev.html"

  SetOutPath "$INSTDIR\assets"
  File "${ROOT_DIR}\assets\ysbase.ico"
  File "${ROOT_DIR}\deploy\installers\windows\update-path.ps1"

  SetOutPath "$INSTDIR"
  File "${STAGE_DIR}\README.md"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKLM "${REG_APP_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "${REG_APP_KEY}" "Version" "${VERSION}"

  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "URLInfoAbout" "${APP_URL}"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\assets\ysbase.ico"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${REG_UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKLM "${REG_UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${REG_UNINSTALL_KEY}" "NoRepair" 1

  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "${REG_UNINSTALL_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "YSBASE Studio Desktop App" SecDesktop
  SetOutPath "$INSTDIR\bin"
  File /nonfatal "${STAGE_DIR}\bin\ysbase-console-desktop.exe"
SectionEnd

Section "Add YSBASE to System PATH" SecPath
  DetailPrint "Adding $INSTDIR\bin to system PATH..."
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\assets\update-path.ps1" -Action add -Dir "$INSTDIR\bin" -Scope Machine'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Warning: failed to update system PATH (exit code $0). Add $INSTDIR\bin manually."
  ${EndIf}
SectionEnd

Section "Start Menu Shortcuts" SecStartMenu
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  IfFileExists "$INSTDIR\bin\ysbase-console-desktop.exe" 0 +2
    CreateShortcut "$SMPROGRAMS\${APP_NAME}\YSBASE Studio Desktop.lnk" "$INSTDIR\bin\ysbase-console-desktop.exe" "" "$INSTDIR\assets\ysbase.ico" 0
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\YSBASE Quick Start Shell.lnk" "$SYSDIR\cmd.exe" '/k "title YSBASE CLI & echo YSBASE ready. Start server: ysbased serve --data-dir %USERPROFILE%\ysbase-data --allow-plaintext-loopback & ysbased version"' "$INSTDIR\assets\ysbase.ico" 0
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\YSBASE Developer Guide.lnk" "$INSTDIR\docs\dev.html" "" "$INSTDIR\assets\ysbase.ico" 0
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\Uninstall YSBASE.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\assets\ysbase.ico" 0
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "Installs ysbased server/CLI, ysbase-console web admin, documentation, and uninstaller."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "Installs the native YSBASE Studio Desktop application (WebView2)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPath} "Appends the YSBASE bin directory to the system PATH so ysbased is available in new terminals."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecStartMenu} "Creates Start Menu shortcuts for Studio Desktop, Quick Start CLI shell, and documentation."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  SetRegView 64

  IfFileExists "$INSTDIR\assets\update-path.ps1" 0 +4
    DetailPrint "Removing $INSTDIR\bin from system PATH..."
    nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\assets\update-path.ps1" -Action remove -Dir "$INSTDIR\bin" -Scope Machine'
    Pop $0

  Delete "$SMPROGRAMS\${APP_NAME}\YSBASE Studio Desktop.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\YSBASE Quick Start Shell.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\YSBASE Developer Guide.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Uninstall YSBASE.lnk"
  RMDir "$SMPROGRAMS\${APP_NAME}"

  Delete "$INSTDIR\bin\ysbased.exe"
  Delete "$INSTDIR\bin\ysbase-console.exe"
  Delete "$INSTDIR\bin\ysbase-console-desktop.exe"
  RMDir "$INSTDIR\bin"

  Delete "$INSTDIR\docs\dev.html"
  RMDir "$INSTDIR\docs"

  Delete "$INSTDIR\assets\ysbase.ico"
  Delete "$INSTDIR\assets\update-path.ps1"
  RMDir "$INSTDIR\assets"

  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"

  DeleteRegKey HKLM "${REG_UNINSTALL_KEY}"
  DeleteRegKey HKLM "${REG_APP_KEY}"
SectionEnd
