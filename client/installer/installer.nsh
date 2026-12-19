; Custom NSIS include for CBT Exam Client (Phase 6D).
; Features:
;   - Silent install/uninstall support: CBT-Client-Setup.exe /S
;   - Optional Windows login startup (unchecked by default in interactive UI)
;   - Silent CLI switch: CBT-Client-Setup.exe /S /AUTOSTART
;   - Clean removal of the Run registry entry on uninstall

!include "FileFunc.nsh"
!include "LogicLib.nsh"
!ifndef BUILD_UNINSTALLER
  !include "nsDialogs.nsh"
!endif

!macro customHeader
  !ifndef BUILD_UNINSTALLER
    Var AutoStartDialog
    Var AutoStartCheckbox
    Var AutoStartState
  !endif
!macroend

!macro customInit
  !ifndef BUILD_UNINSTALLER
    StrCpy $AutoStartState ${BST_UNCHECKED}
  !endif
!macroend

!ifndef BUILD_UNINSTALLER
  Function CbtAutoStartPageCreate
    ${If} ${Silent}
      Abort
    ${EndIf}

    nsDialogs::Create 1018
    Pop $AutoStartDialog
    ${If} $AutoStartDialog == error
      Abort
    ${EndIf}

    ${NSD_CreateLabel} 0 0 100% 24u "Optional Windows startup setting for ${PRODUCT_NAME}:"
    Pop $0

    ${NSD_CreateCheckbox} 0 30u 100% 14u "Start ${PRODUCT_NAME} automatically at Windows login"
    Pop $AutoStartCheckbox
    ${NSD_SetState} $AutoStartCheckbox $AutoStartState

    ${NSD_CreateLabel} 0 54u 100% 36u "Leave unchecked for standard installations. For silent mass deployment with auto-start enabled, pass the /AUTOSTART switch."
    Pop $0

    nsDialogs::Show
  FunctionEnd

  Function CbtAutoStartPageLeave
    ${NSD_GetState} $AutoStartCheckbox $AutoStartState
  FunctionEnd
!endif

!macro customPageAfterChangeDir
  !ifndef BUILD_UNINSTALLER
    Page custom CbtAutoStartPageCreate CbtAutoStartPageLeave
  !endif
!macroend

!macro customInstall
  !ifndef BUILD_UNINSTALLER
    Var /GLOBAL CmdLineParams
    Var /GLOBAL AutoStartFlag
    Var /GLOBAL ShouldAutoStart

    StrCpy $ShouldAutoStart "0"
    ${If} $AutoStartState == ${BST_CHECKED}
      StrCpy $ShouldAutoStart "1"
    ${EndIf}

    ${GetParameters} $CmdLineParams
    ClearErrors
    ${GetOptions} $CmdLineParams "/AUTOSTART" $AutoStartFlag
    ${IfNot} ${Errors}
      StrCpy $ShouldAutoStart "1"
    ${EndIf}

    ${If} $ShouldAutoStart == "1"
      WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCT_NAME}" '"$INSTDIR\${APP_EXECUTABLE_FILENAME}"'
    ${Else}
      DeleteRegValue HKLM "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCT_NAME}"
    ${EndIf}
  !endif
!macroend

!macro customUnInstall
  DeleteRegValue HKLM "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCT_NAME}"
!macroend
