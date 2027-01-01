//! The sizes of the main window: the workbench, or the small window KiCad's button opens beside the layout.

use tauri::{LogicalSize, Window};

/// (width, height, least width, least height) in logical pixels, and whether the window stays above the others.
fn shape(mode: &str) -> Option<((f64, f64, f64, f64), bool)> {
    match mode {
        "panel" => Some(((420.0, 720.0, 380.0, 480.0), true)),
        "setup" => Some(((960.0, 720.0, 760.0, 480.0), true)),
        "tree" => Some(((1300.0, 780.0, 1000.0, 480.0), true)),
        "full" => Some(((1600.0, 960.0, 1280.0, 720.0), false)),
        _ => None,
    }
}

#[tauri::command]
pub fn window_mode(window: Window, mode: String) -> Result<(), String> {
    let ((w, h, min_w, min_h), on_top) = shape(&mode).ok_or_else(|| format!("unknown window mode {mode:?}"))?;
    let set = || -> tauri::Result<()> {
        if window.is_maximized()? {
            window.unmaximize()?;
        }
        window.set_min_size(Some(LogicalSize::new(min_w, min_h)))?;
        window.set_size(LogicalSize::new(w, h))?;
        window.set_always_on_top(on_top)
    };
    set().map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_mode_is_at_least_its_least_size_and_only_the_workbench_goes_behind() {
        for mode in ["panel", "setup", "tree", "full"] {
            let ((w, h, min_w, min_h), on_top) = shape(mode).unwrap();
            assert!(w >= min_w && h >= min_h, "{mode}");
            assert_eq!(on_top, mode != "full");
        }
        assert!(shape("other").is_none());
    }
}
