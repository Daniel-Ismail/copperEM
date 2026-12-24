; An update installs over the old version. The engine is a folder of several hundred files, and the installer only
; overwrites files that still exist under the same name, so libraries of the old engine would stay next to the new ones.
; Remove the old engine first, but only a folder that holds our engine.
!macro NSIS_HOOK_PREINSTALL
  IfFileExists "$INSTDIR\engine\emsolver.exe" 0 copperem_no_old_engine
    RMDir /r "$INSTDIR\engine"
  copperem_no_old_engine:
!macroend

; Tauri's uninstaller keeps the key that remembers the installation folder, but Store certification wants no registry entries
; left behind. Remove it, and the one 0.1.0 wrote under its publisher name "CopperEM". An update still needs the first one.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    DeleteRegKey SHCTX "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty SHCTX "${MANUKEY}"
    DeleteRegKey SHCTX "Software\CopperEM\CopperEM"
    DeleteRegKey /ifempty SHCTX "Software\CopperEM"
  ${EndIf}
!macroend
