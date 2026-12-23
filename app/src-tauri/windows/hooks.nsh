; An update installs over the old version. The engine is a folder of several hundred files, and the installer only
; overwrites files that still exist under the same name, so libraries of the old engine would stay next to the new ones.
; Remove the old engine first, but only a folder that holds our engine.
!macro NSIS_HOOK_PREINSTALL
  IfFileExists "$INSTDIR\engine\emsolver.exe" 0 copperem_no_old_engine
    RMDir /r "$INSTDIR\engine"
  copperem_no_old_engine:
!macroend
