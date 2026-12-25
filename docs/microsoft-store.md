# Microsoft Store version

The Store is the free way to a CopperEM that Windows installs without a warning: Microsoft signs an MSIX package itself after
certification ([code signing options](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)).
An `.exe` or `.msi` in the Store would still need our own certificate, and so would every download outside the Store.

CI builds the package on every change (`tools/release/msix_windows.ps1`) and tests it (`smoke_msix.ps1`): it signs a copy with a
throwaway certificate, installs it, runs the engine self-test inside the package, installs the KiCad plugin, passes hand-offs from
the plugin's launcher to the app and uninstalls everything. The artifact `store-package` of the `ci` or `release` run holds the
unsigned `.msix`. The test also runs Microsoft's Windows App Certification Kit on it. It is not on the GitHub Release, because Windows does not install it before the Store has signed it.

## First submission (account owner only)

1. Create a free **individual developer** account at <https://storedeveloper.microsoft.com> ("Get started for free"). It needs a
   Microsoft account, a government ID and a selfie.
2. In Partner Center create a new MSIX app and reserve the name **CopperEM**.
3. Open *Product identity* and copy *Package/Identity/Name*, *Package/Identity/Publisher* and *PublisherDisplayName* into
   `app/src-tauri/windows/store.json`. They are public values, not secrets. Merge that to `main`: the next `store-package`
   artifact is the one to upload.
4. Fill in the submission: price *Free*, the category, the age rating questionnaire, a description and screenshots. Start the
   description with *Requires the Microsoft Edge WebView2 Runtime, which is part of Windows 11* (policy 10.2.4: dependencies come
   first), and mention that the KiCad link needs KiCad 10. Privacy policy:
   `https://copperem.com/privacy/` (Store policy 10.5.1 asks every desktop app for one). The page must be online.
5. `runFullTrust` needs a reason. For example: *CopperEM is a desktop application (Win32) that runs its solver as a separate local
   process and reads the board files the user opens.*
6. Upload the `.msix` and submit it for certification.

## How our Windows files meet the Store's rules

The rules for [MSIX](https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msix/app-package-requirements) and for
[`.exe` and `.msi`](https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msi/app-package-requirements), with the
[certification tests](https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msi/app-certification-process). The Store
does not take a zip, so the portable version only shares the files. "CI" means a smoke test fails when it stops being true.

| Rule | Store `.msix` | `.exe` | `.msi` | Portable |
|---|---|---|---|---|
| Signed by a trusted authority | the Store signs it | **no** | **no** | **no** |
| Nothing is downloaded during setup | yes | yes | yes | no setup |
| Installs silently | yes (CI) | yes, `/S` (CI) | yes, `/qn` (CI) | no setup |
| Installs without administrator rights | yes | yes, per user | no, Windows asks | yes |
| Name, version and publisher in Settings > Apps, and a Start menu entry | yes | yes (CI) | yes (CI) | none |
| Uninstalls cleanly | yes (CI) | yes (CI) | yes (CI) | delete the folder (CI) |
| No other software, drivers or services | yes | yes | yes | yes |
| Passes the Windows App Certification Kit | yes (CI) | the kit tests packages only | the kit tests packages only | the kit tests packages only |

CopperEM needs Microsoft's WebView2. The installers used to download it when it was missing, which the Store does not allow, and
including it makes each of them about 300 MB larger. So they leave it alone (`webviewInstallMode: skip`): Windows 11 and most
Windows 10 PCs have it, and on the others CopperEM shows a message with the download link when it starts.

The missing signature needs a paid certificate, so the `.exe` and `.msi` cannot be submitted to the Store and show the SmartScreen
warning outside it. Everything else is in place for the day there is one. Uninstalling the `.exe` or `.msi` version keeps the
settings in `%LOCALAPPDATA%\dev.copperem.app`; the `.exe` version's uninstaller has a box that deletes them.

## What differs from the installers

- **Version.** The Store refuses a version that starts with 0, so its major number is ours plus one: 0.1.0 is 1.1.0.0 there.
- **KiCad plugin.** The launcher starts the package's execution alias, a path that stays the same over updates, and hands KiCad's
  connection over in the package's `LocalState` folder (`app/src-tauri/src/package.rs`).
- **Updates** come from the Store. Uninstalling removes the settings too, but not the plugin folder in KiCad: remove that first with
  *Tools > Remove KiCad plugin*.
- **LGPL libraries.** Windows does not let anyone change a file of an installed Store package. The portable version and the
  installers of the same release hold the same engine as an ordinary folder, where a user can replace them, so keep publishing
  those next to the Store version.
