//! I7: the window close while the project has unsaved changes. The webview keeps the shell told whether it is dirty
//! (`set_dirty`); a close request while dirty is held back and sent to the webview (`app://close-requested`), which asks
//! Save / Discard / Cancel and closes the window (`close_window`) only once the answer allows it.

use std::sync::atomic::{AtomicBool, Ordering};

use tauri::{Emitter, Manager, Window};

pub const CLOSE_REQUESTED_EVENT: &str = "app://close-requested";

/// Managed state: whether the project has unsaved changes, and whether the webview has confirmed a close.
#[derive(Default)]
pub struct CloseGuard {
    dirty: AtomicBool,
    confirmed: AtomicBool,
}

impl CloseGuard {
    pub fn set_dirty(&self, dirty: bool) {
        self.dirty.store(dirty, Ordering::SeqCst);
    }

    /// The webview answered Save (and saved) or Discard: the next close request goes through.
    pub fn confirm(&self) {
        self.confirmed.store(true, Ordering::SeqCst);
    }

    /// Whether a close request must be held back and the webview asked first.
    pub fn hold_close(&self) -> bool {
        self.dirty.load(Ordering::SeqCst) && !self.confirmed.load(Ordering::SeqCst)
    }
}

/// On `CloseRequested`: true when the close was held back (the webview is asked); false when the window may close.
pub fn intercept(window: &Window) -> bool {
    if !window.state::<CloseGuard>().hold_close() {
        return false;
    }
    let _ = window.emit_to(window.label(), CLOSE_REQUESTED_EVENT, ());
    true
}

#[tauri::command]
pub fn set_dirty(state: tauri::State<'_, CloseGuard>, dirty: bool) {
    state.set_dirty(dirty)
}

#[tauri::command]
pub fn close_window(window: Window, state: tauri::State<'_, CloseGuard>) -> Result<(), String> {
    state.confirm();
    window.close().map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_clean_window_closes_at_once() {
        let g = CloseGuard::default();
        assert!(!g.hold_close());
    }

    #[test]
    fn a_dirty_window_is_held_until_the_webview_confirms() {
        let g = CloseGuard::default();
        g.set_dirty(true);
        assert!(g.hold_close());
        assert!(g.hold_close(), "every request while dirty asks again");
        g.confirm();
        assert!(!g.hold_close(), "the close the webview asked for goes through");
    }

    #[test]
    fn saving_clears_the_hold() {
        let g = CloseGuard::default();
        g.set_dirty(true);
        g.set_dirty(false);
        assert!(!g.hold_close());
    }
}
