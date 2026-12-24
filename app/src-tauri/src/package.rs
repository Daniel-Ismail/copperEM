//! Windows: running from the Microsoft Store package (MSIX, tools/release/msix_windows.ps1).
//!
//! Two things differ there, and both concern the KiCad plugin, whose launcher runs outside the package:
//! - The app's folder (`C:\Program Files\WindowsApps\<name>_<version>_…`) changes with every update, and a program started
//!   from it directly does not run as the package. The launcher starts the package's execution alias instead, which Windows
//!   keeps at one path.
//! - What the app creates under `%LOCALAPPDATA%` lands in a private copy that only the package sees, so the usual hand-off
//!   folder is not one folder for both sides. The package's own `LocalState` folder is real, and the same for both.

use std::path::{Path, PathBuf};

/// The alias in the package's manifest (`uap5:ExecutionAlias`).
pub const ALIAS: &str = "copperem.exe";

/// The package's family name when the app runs from one: it stays the same over updates.
pub fn family_name() -> Option<String> {
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::ERROR_SUCCESS;
        use windows_sys::Win32::Storage::Packaging::Appx::{GetCurrentPackageFamilyName, PACKAGE_FAMILY_NAME_MAX_LENGTH};
        let mut buf = [0u16; PACKAGE_FAMILY_NAME_MAX_LENGTH as usize + 1];
        let mut len = buf.len() as u32;
        // SAFETY: `len` is the buffer's length; on success it is the length written, the closing NUL included.
        let rc = unsafe { GetCurrentPackageFamilyName(&mut len, buf.as_mut_ptr()) };
        if rc == ERROR_SUCCESS && len > 1 {
            return String::from_utf16(&buf[..len as usize - 1]).ok();
        }
    }
    None
}

/// Where Windows puts the alias: the package's own folder, so another program's `copperem.exe` alias cannot take its place.
pub fn alias_path(local_app_data: &Path, family: &str) -> PathBuf {
    local_app_data.join("Microsoft").join("WindowsApps").join(family).join(ALIAS)
}

/// The package's `LocalState` folder.
pub fn local_state(local_app_data: &Path, family: &str) -> PathBuf {
    local_app_data.join("Packages").join(family).join("LocalState")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_paths_hold_the_family_name_and_no_version() {
        let local = Path::new("local");
        let family = "DanielIsmail.CopperEM_1a2b3c4d5e6f7";
        assert_eq!(alias_path(local, family), local.join("Microsoft").join("WindowsApps").join(family).join("copperem.exe"));
        assert_eq!(local_state(local, family), local.join("Packages").join(family).join("LocalState"));
    }

    #[test]
    fn a_program_outside_a_package_has_no_family_name() {
        assert_eq!(family_name(), None);
    }
}
