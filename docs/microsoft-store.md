# Microsoft Store version

The Store is the free way to a CopperEM that Windows installs without a warning: Microsoft signs an MSIX package itself after
certification ([code signing options](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)).
An `.exe` or `.msi` in the Store would still need our own certificate, and so would every download outside the Store.

CI builds the package on every change (`tools/release/msix_windows.ps1`) and tests it (`smoke_msix.ps1`): it signs a copy with a
throwaway certificate, installs it, runs the engine self-test inside the package, installs the KiCad plugin, passes hand-offs from
the plugin's launcher to the app and uninstalls everything. The artifact `store-package` of the `ci` or `release` run holds the
unsigned `.msix`. It is not on the GitHub Release, because Windows does not install it before the Store has signed it.

## First submission (account owner only)

1. Create a free **individual developer** account at <https://storedeveloper.microsoft.com> ("Get started for free"). It needs a
   Microsoft account, a government ID and a selfie.
2. In Partner Center create a new MSIX app and reserve the name **CopperEM**.
3. Open *Product identity* and copy *Package/Identity/Name*, *Package/Identity/Publisher* and *PublisherDisplayName* into
   `app/src-tauri/windows/store.json`. They are public values, not secrets. Merge that to `main`: the next `store-package`
   artifact is the one to upload.
4. Fill in the submission: price *Free*, the category, the age rating questionnaire, a description and screenshots. Privacy policy:
   `https://copperem.com/privacy/` (Store policy 10.5.1 asks every desktop app for one). The page must be online.
5. `runFullTrust` needs a reason. For example: *CopperEM is a desktop application (Win32) that runs its solver as a separate local
   process and reads the board files the user opens.*
6. Upload the `.msix` and submit it for certification.

## What differs from the installers

- **Version.** The Store refuses a version that starts with 0, so its major number is ours plus one: 0.1.0 is 1.1.0.0 there.
- **KiCad plugin.** The launcher starts the package's execution alias, a path that stays the same over updates, and hands KiCad's
  connection over in the package's `LocalState` folder (`app/src-tauri/src/package.rs`).
- **Updates** come from the Store. Uninstalling removes the settings too, but not the plugin folder in KiCad: remove that first with
  *Tools > Remove KiCad plugin*.
- **LGPL libraries.** Windows does not let anyone change a file of an installed Store package. The portable version and the
  installers of the same release hold the same engine as an ordinary folder, where a user can replace them, so keep publishing
  those next to the Store version.
