//! Writes the 3D view's Save PNG image: the webview has no file system access, so it sends the bytes and the path the
//! user picked in the native save dialog.

use std::path::Path;

const PNG_MAGIC: [u8; 8] = [137, 80, 78, 71, 13, 10, 26, 10];

/// Writes `bytes` to `path`. Only a PNG (by its signature) to an absolute `.png` path; the error is a sentence for the log.
pub fn write_png(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if !path.is_absolute() {
        return Err(format!("{}: the image path must be absolute", path.display()));
    }
    if !path.extension().is_some_and(|e| e.eq_ignore_ascii_case("png")) {
        return Err(format!("{}: the image path must end in .png", path.display()));
    }
    if !bytes.starts_with(&PNG_MAGIC) {
        return Err("the image is not a PNG".to_string());
    }
    std::fs::write(path, bytes).map_err(|e| format!("{}: {e}", path.display()))
}

/// Async (off the main thread): a large image is written without blocking the window.
#[tauri::command]
pub async fn save_png(path: String, bytes: Vec<u8>) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || write_png(Path::new(&path), &bytes))
        .await
        .map_err(|e| format!("the image could not be written: {e}"))?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn png() -> Vec<u8> {
        let mut v = PNG_MAGIC.to_vec();
        v.extend_from_slice(b"rest");
        v
    }

    #[test]
    fn writes_a_png_to_an_absolute_png_path() {
        let dir = std::env::temp_dir().join(format!("copperem-image-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join("view.PNG");
        write_png(&p, &png()).unwrap();
        assert_eq!(std::fs::read(&p).unwrap(), png());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_relative_paths_other_extensions_and_non_png_bytes() {
        assert!(write_png(Path::new("view.png"), &png()).unwrap_err().contains("absolute"));
        let abs = std::env::temp_dir().join("view.html");
        assert!(write_png(&abs, &png()).unwrap_err().contains(".png"));
        let abs = std::env::temp_dir().join("view.png");
        assert_eq!(write_png(&abs, b"<html>").unwrap_err(), "the image is not a PNG");
    }
}
