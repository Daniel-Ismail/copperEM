//! The THIRD_PARTY_NOTICES text, shipped with every bundle as a Tauri resource and shown from Help > About.

use std::path::Path;

use tauri::path::BaseDirectory;
use tauri::{AppHandle, Manager};

/// File name of the resource (the bundle config maps `resources/THIRD_PARTY_NOTICES.txt` to it).
pub const NOTICES_FILE: &str = "THIRD_PARTY_NOTICES.txt";

/// Reads the notices file; the error is a sentence for the About dialog.
pub fn read_notices(path: &Path) -> Result<String, String> {
    std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))
}

#[tauri::command]
pub fn third_party_notices(app: AppHandle) -> Result<String, String> {
    let path = app.path().resolve(NOTICES_FILE, BaseDirectory::Resource).map_err(|e| e.to_string())?;
    read_notices(&path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_shipped_notices_and_names_the_path_when_missing() {
        let shipped = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources").join(NOTICES_FILE);
        assert!(read_notices(&shipped).unwrap().contains("THIRD-PARTY NOTICES"));
        let err = read_notices(Path::new("/no/such/notices.txt")).unwrap_err();
        assert!(err.starts_with("/no/such/notices.txt"), "{err}");
    }
}
