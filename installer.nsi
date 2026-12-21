Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

Name "GigaAM Transcribe"
OutFile "${SETUP_EXE}"
InstallDir "$LOCALAPPDATA\Programs\GigaAM Transcribe"
InstallDirRegKey HKCU "Software\GigaAM Transcribe" "InstallDir"
RequestExecutionLevel user
SetCompressor zlib
VIProductVersion "2.3.0.0"
VIAddVersionKey /LANG=1049 "ProductName" "GigaAM Transcribe"
VIAddVersionKey /LANG=1049 "FileDescription" "Установщик GigaAM Transcribe"
VIAddVersionKey /LANG=1049 "FileVersion" "2.3.0"
VIAddVersionKey /LANG=1049 "ProductVersion" "2.3.0"
VIAddVersionKey /LANG=1049 "LegalCopyright" "GigaAM Transcribe. Лицензии компонентов включены."

!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\GigaAMTranscribe.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Запустить GigaAM Transcribe"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Var portable

Function .onInit
    ${IfNot} ${RunningX64}
        MessageBox MB_ICONSTOP "Для приложения требуется 64-разрядная Windows."
        Abort
    ${EndIf}
    ${GetParameters} $R0
    ClearErrors
    ${GetOptions} $R0 "/PORTABLE" $R1
    ${IfNot} ${Errors}
        StrCpy $portable "1"
    ${EndIf}
FunctionEnd

Section "GigaAM Transcribe"
    SetOutPath "$INSTDIR"
    File /r "${APP_DIR}\*"
    ${If} $portable != "1"
        WriteUninstaller "$INSTDIR\Uninstall.exe"
        WriteRegStr HKCU "Software\GigaAM Transcribe" "InstallDir" "$INSTDIR"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "DisplayName" "GigaAM Transcribe"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "DisplayVersion" "2.3.0"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "DisplayIcon" "$INSTDIR\GigaAMTranscribe.exe"
        WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
        WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "NoModify" 1
        WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe" "NoRepair" 1
        CreateShortCut "$SMPROGRAMS\GigaAM Transcribe.lnk" "$INSTDIR\GigaAMTranscribe.exe"
    ${EndIf}
SectionEnd

Section "Uninstall"
    Delete "$SMPROGRAMS\GigaAM Transcribe.lnk"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GigaAMTranscribe"
    DeleteRegKey HKCU "Software\GigaAM Transcribe"
    !include "${UNINSTALL_MANIFEST}"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
