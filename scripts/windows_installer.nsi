; MindSportsStudio per-user Windows installer (NSIS 3 Unicode).
; Built by scripts/package_release.py with:
;   makensis /DAPP_VERSION=... /DAPP_SOURCE=... /DOUTPUT_FILE=... windows_installer.nsi

Unicode True
!include "MUI2.nsh"

!ifndef APP_VERSION
  !define APP_VERSION "1.0.0"
!endif
!ifndef APP_SOURCE
  !error "APP_SOURCE must point to the staged MindSportsStudio directory"
!endif
!ifndef OUTPUT_FILE
  !define OUTPUT_FILE "MindSportsStudio-windows-x64-setup.exe"
!endif

!define APP_NAME "MindSportsStudio"
!define APP_EXE "MindSportsStudio.exe"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MindSportsStudio"

Name "${APP_NAME} ${APP_VERSION}"
Caption "${APP_NAME} ${APP_VERSION} 安装程序"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\MindSportsStudio"
InstallDirRegKey HKCU "Software\MindSportsStudio" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ShowInstDetails show
ShowUninstDetails show
BrandingText "${APP_NAME} ${APP_VERSION}"

!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "运行 ${APP_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Section "MindSportsStudio" SecMain
  SetOutPath "$INSTDIR"
  File /r "${APP_SOURCE}\*.*"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "Software\MindSportsStudio" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\MindSportsStudio" "Version" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "MindSportsStudio"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1

  CreateDirectory "$SMPROGRAMS\MindSportsStudio"
  CreateShortCut "$SMPROGRAMS\MindSportsStudio\MindSportsStudio.lnk" "$INSTDIR\${APP_EXE}"
  CreateShortCut "$SMPROGRAMS\MindSportsStudio\卸载 MindSportsStudio.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortCut "$DESKTOP\MindSportsStudio.lnk" "$INSTDIR\${APP_EXE}"
SectionEnd

Section "Uninstall"
  RMDir /r "$INSTDIR"
  Delete "$SMPROGRAMS\MindSportsStudio\MindSportsStudio.lnk"
  Delete "$SMPROGRAMS\MindSportsStudio\卸载 MindSportsStudio.lnk"
  RMDir "$SMPROGRAMS\MindSportsStudio"
  Delete "$DESKTOP\MindSportsStudio.lnk"
  DeleteRegKey HKCU "Software\MindSportsStudio"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
SectionEnd
