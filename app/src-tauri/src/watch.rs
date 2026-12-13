//! Board file watching (R45). The webview has no file system access: the shell watches the open project's board itself
//! and emits `board://changed` when its copper may have changed on disk. The payload `{gen}` is the generation the
//! webview gave `watch_board` (I15): a late, debounced event of an earlier watch is told from the current one.
//!
//! The board's parent folder is watched, non-recursively, and events are filtered by file name: KiCad and most editors
//! save by writing a temporary file and renaming it over the board, which would end a watch on the file's own inode.
//! Paths are canonicalized first so a symlinked home or folder watches the real location. Access events (the engine's
//! own `board.open`, KiCad opening the file, an indexer) are never changes.

use std::ffi::OsStr;
use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::Mutex;
use std::time::Duration;

use notify::event::{ModifyKind, RenameMode};
use notify::{Event, EventKind, RecommendedWatcher, RecursiveMode, Watcher};
use serde::Serialize;
use tauri::{AppHandle, Emitter};

/// Quiet time after the last change before `board://changed` is emitted.
pub const DEBOUNCE: Duration = Duration::from_millis(500);
pub const CHANGED_EVENT: &str = "board://changed";

/// The `board://changed` payload: the generation of the watch that saw the change.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Changed {
    pub gen: u64,
}

/// Whether `event` means the content of the board file called `name` may have changed: create, modify of the data and
/// rename-to (the last step of a rename-save). Access, metadata-only changes, removals and renames away are not changes,
/// and neither is any other file.
pub fn is_board_change(event: &Event, name: impl AsRef<OsStr>) -> bool {
    let name = name.as_ref();
    let is_board = |p: &PathBuf| p.file_name() == Some(name);
    match event.kind {
        EventKind::Create(_) => event.paths.iter().any(is_board),
        EventKind::Modify(ModifyKind::Data(_)) | EventKind::Modify(ModifyKind::Any) => event.paths.iter().any(is_board),
        EventKind::Modify(ModifyKind::Name(RenameMode::To)) | EventKind::Modify(ModifyKind::Name(RenameMode::Any)) => {
            event.paths.iter().any(is_board)
        }
        // [from, to]: only the destination counts
        EventKind::Modify(ModifyKind::Name(RenameMode::Both)) => event.paths.last().is_some_and(is_board),
        _ => false,
    }
}

/// The canonical path of an existing board file. Errors name the problem in words the UI can show.
pub fn validate_board_path(path: &str) -> Result<PathBuf, String> {
    let p = std::path::Path::new(path);
    let ext_ok = p.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("kicad_pcb"));
    if !ext_ok {
        return Err(format!("not a KiCad board (.kicad_pcb): {path}"));
    }
    let canon = std::fs::canonicalize(p).map_err(|e| match e.kind() {
        std::io::ErrorKind::NotFound => format!("board file does not exist: {path}"),
        _ => format!("cannot resolve {path}: {e}"),
    })?;
    if !canon.is_file() {
        return Err(format!("not a file: {path}"));
    }
    Ok(canon)
}

/// Trailing-edge debounce: calls `fire` once `window` after the last tick of a burst. Returns when the sender is gone.
pub fn debounce(rx: Receiver<()>, window: Duration, fire: impl Fn()) {
    while rx.recv().is_ok() {
        loop {
            match rx.recv_timeout(window) {
                Ok(()) => continue,
                Err(RecvTimeoutError::Timeout) => { fire(); break }
                Err(RecvTimeoutError::Disconnected) => return,
            }
        }
    }
}

/// A running watch. Dropping it stops the notifications and ends the debounce thread.
pub struct BoardWatch {
    _watcher: RecommendedWatcher,
}

/// Watches the board's folder and calls `on_change` (debounced by `window`) for each change to the board file.
pub fn start_watch(path: &str, window: Duration, on_change: impl Fn() + Send + 'static) -> Result<BoardWatch, String> {
    let board = validate_board_path(path)?;
    let dir = board.parent().ok_or_else(|| format!("board has no folder: {path}"))?.to_path_buf();
    let name = board.file_name().ok_or_else(|| format!("board has no file name: {path}"))?.to_os_string();
    let (tx, rx) = mpsc::channel::<()>();
    let mut watcher = notify::recommended_watcher(move |res: notify::Result<Event>| {
        if let Ok(event) = res {
            if is_board_change(&event, &name) {
                let _ = tx.send(());
            }
        }
    })
    .map_err(|e| format!("cannot watch {path}: {e}"))?;
    watcher.watch(&dir, RecursiveMode::NonRecursive).map_err(|e| format!("cannot watch {path}: {e}"))?;
    std::thread::spawn(move || debounce(rx, window, on_change));
    Ok(BoardWatch { _watcher: watcher })
}

/// Managed state: the one active board watch.
#[derive(Default)]
pub struct BoardWatcher(Mutex<Option<BoardWatch>>);

impl BoardWatcher {
    /// Replaces the active watch (the old one stops) with a watch on `path`; each change is passed to `emit` tagged `gen`.
    pub fn watch_with(&self, path: &str, gen: u64, emit: impl Fn(Changed) + Send + 'static) -> Result<(), String> {
        self.stop(); // a failed switch must not leave the previous board watched
        let w = start_watch(path, DEBOUNCE, move || emit(Changed { gen }))?;
        *self.0.lock().map_err(|e| e.to_string())? = Some(w);
        Ok(())
    }

    /// `watch_with`, emitting `board://changed` to the webview.
    pub fn watch(&self, app: &AppHandle, path: &str, gen: u64) -> Result<(), String> {
        let handle = app.clone();
        self.watch_with(path, gen, move |c| { let _ = handle.emit(CHANGED_EVENT, c); })
    }

    /// Stops watching. Safe when nothing is watched.
    pub fn stop(&self) {
        if let Ok(mut g) = self.0.lock() { g.take(); }
    }
}

#[tauri::command]
pub fn watch_board(app: AppHandle, state: tauri::State<'_, BoardWatcher>, path: String, gen: u64) -> Result<(), String> {
    state.watch(&app, &path, gen)
}

#[tauri::command]
pub fn unwatch_board(state: tauri::State<'_, BoardWatcher>) {
    state.stop()
}

#[cfg(test)]
mod tests {
    use super::*;
    use notify::event::{AccessKind, AccessMode, CreateKind, DataChange, MetadataKind, ModifyKind, RemoveKind, RenameMode};
    use notify::{Event, EventKind};
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;
    use std::time::Duration;

    fn ev(kind: EventKind, p: &str) -> Event {
        Event::new(kind).add_path(PathBuf::from(p))
    }
    const BOARD: &str = "/p/demo.kicad_pcb";

    #[test]
    fn access_events_are_ignored() {
        for k in [
            EventKind::Access(AccessKind::Open(AccessMode::Any)),
            EventKind::Access(AccessKind::Read),
            EventKind::Access(AccessKind::Close(AccessMode::Write)),
        ] {
            assert!(!is_board_change(&ev(k, BOARD), "demo.kicad_pcb"), "{k:?}");
        }
    }

    #[test]
    fn modify_create_and_rename_to_on_the_board_pass() {
        for k in [
            EventKind::Modify(ModifyKind::Data(DataChange::Any)),
            EventKind::Modify(ModifyKind::Any),
            EventKind::Create(CreateKind::File),
            EventKind::Modify(ModifyKind::Name(RenameMode::To)),
        ] {
            assert!(is_board_change(&ev(k, BOARD), "demo.kicad_pcb"), "{k:?}");
        }
        // a rename-both event names the board as its destination
        let both = Event::new(EventKind::Modify(ModifyKind::Name(RenameMode::Both)))
            .add_path(PathBuf::from("/p/.tmp123")).add_path(PathBuf::from(BOARD));
        assert!(is_board_change(&both, "demo.kicad_pcb"));
    }

    #[test]
    fn other_files_and_other_kinds_are_ignored() {
        let k = EventKind::Modify(ModifyKind::Data(DataChange::Any));
        assert!(!is_board_change(&ev(k, "/p/other.kicad_pcb"), "demo.kicad_pcb"));
        assert!(!is_board_change(&ev(k, "/p/demo.kicad_pcb-bak"), "demo.kicad_pcb"));
        assert!(!is_board_change(&ev(k, "/p/.demo.kicad_pcb.lck"), "demo.kicad_pcb"));
        // the temporary file of a rename-save is not the board; only its rename-to is
        assert!(!is_board_change(&ev(EventKind::Modify(ModifyKind::Name(RenameMode::From)), BOARD), "demo.kicad_pcb"));
        assert!(!is_board_change(&ev(EventKind::Modify(ModifyKind::Metadata(MetadataKind::Any)), BOARD), "demo.kicad_pcb"));
        assert!(!is_board_change(&ev(EventKind::Remove(RemoveKind::File), BOARD), "demo.kicad_pcb"));
        assert!(!is_board_change(&Event::new(k), "demo.kicad_pcb")); // no path at all
    }

    fn scratch(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("copperem-watch-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn validation_rejects_wrong_extension_missing_files_and_directories() {
        let d = scratch("validate");
        let txt = d.join("a.txt");
        std::fs::write(&txt, "x").unwrap();
        let err = validate_board_path(txt.to_str().unwrap()).unwrap_err();
        assert!(err.contains(".kicad_pcb"), "{err}");
        let missing = d.join("nope.kicad_pcb");
        assert!(validate_board_path(missing.to_str().unwrap()).unwrap_err().contains("does not exist"));
        let dir = d.join("folder.kicad_pcb");
        std::fs::create_dir(&dir).unwrap();
        assert!(validate_board_path(dir.to_str().unwrap()).unwrap_err().contains("not a file"));
        assert!(validate_board_path("").is_err());
        let ok = d.join("b.kicad_pcb");
        std::fs::write(&ok, "(kicad_pcb)").unwrap();
        assert_eq!(validate_board_path(ok.to_str().unwrap()).unwrap(), std::fs::canonicalize(&ok).unwrap());
        let _ = std::fs::remove_dir_all(&d);
    }

    #[cfg(unix)]
    #[test]
    fn a_symlinked_folder_is_canonicalized() {
        let d = scratch("symlink");
        let real = d.join("real");
        std::fs::create_dir(&real).unwrap();
        std::fs::write(real.join("b.kicad_pcb"), "x").unwrap();
        let link = d.join("home");
        std::os::unix::fs::symlink(&real, &link).unwrap();
        let got = validate_board_path(link.join("b.kicad_pcb").to_str().unwrap()).unwrap();
        assert_eq!(got, std::fs::canonicalize(real.join("b.kicad_pcb")).unwrap());
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn debounce_coalesces_a_burst_into_one_notification() {
        let (tx, rx) = mpsc::channel::<()>();
        let (out_tx, out_rx) = mpsc::channel::<()>();
        let h = std::thread::spawn(move || debounce(rx, Duration::from_millis(80), || { let _ = out_tx.send(()); }));
        for _ in 0..5 { tx.send(()).unwrap(); std::thread::sleep(Duration::from_millis(10)) }
        out_rx.recv_timeout(Duration::from_secs(2)).expect("one notification");
        assert!(out_rx.recv_timeout(Duration::from_millis(250)).is_err(), "only one");
        drop(tx);
        h.join().unwrap(); // the loop ends when the watcher is dropped
    }

    /// Waits up to `ms` for a notification.
    fn fired(rx: &mpsc::Receiver<()>, ms: u64) -> bool { rx.recv_timeout(Duration::from_millis(ms)).is_ok() }

    fn watch(board: &Path) -> (BoardWatch, mpsc::Receiver<()>) {
        let (tx, rx) = mpsc::channel();
        let w = start_watch(board.to_str().unwrap(), Duration::from_millis(60), move || { let _ = tx.send(()); }).unwrap();
        std::thread::sleep(Duration::from_millis(150)); // let the backend arm
        (w, rx)
    }

    #[test]
    fn real_files_reading_is_silent_writing_and_rename_saves_notify() {
        let d = scratch("real");
        let board = d.join("demo.kicad_pcb");
        std::fs::write(&board, "(kicad_pcb v1)").unwrap();
        let (_w, rx) = watch(&board);

        // the engine opening the board, KiCad opening it, an indexer: reads only
        let _ = std::fs::read(&board).unwrap();
        let _ = std::fs::File::open(&board).unwrap();
        assert!(!fired(&rx, 400), "a read is not a change");

        // a rename-save: write a temporary file, rename it over the board
        let tmp = d.join(".demo.kicad_pcb.tmp");
        std::fs::write(&tmp, "(kicad_pcb v2)").unwrap();
        std::fs::rename(&tmp, &board).unwrap();
        assert!(fired(&rx, 2000), "rename-over notifies");
        assert!(!fired(&rx, 400), "once");

        // a rename-save must not end the watch: the next plain write also notifies
        std::fs::write(&board, "(kicad_pcb v3)").unwrap();
        assert!(fired(&rx, 2000), "modify notifies");

        // another file in the folder is not the board
        std::fs::write(d.join("other.txt"), "x").unwrap();
        assert!(!fired(&rx, 400));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn dropping_the_watch_stops_notifications() {
        let d = scratch("drop");
        let board = d.join("demo.kicad_pcb");
        std::fs::write(&board, "x").unwrap();
        let (w, rx) = watch(&board);
        drop(w);
        std::fs::write(&board, "y").unwrap();
        assert!(!fired(&rx, 500));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn each_change_carries_the_generation_of_the_watch_that_saw_it() {
        // I15: the webview ignores a late (debounced) event of an earlier watch by its generation
        assert_eq!(serde_json::to_value(Changed { gen: 7 }).unwrap(), serde_json::json!({ "gen": 7 }));
        let d = scratch("gen");
        let (a, b) = (d.join("a.kicad_pcb"), d.join("b.kicad_pcb"));
        std::fs::write(&a, "a").unwrap();
        std::fs::write(&b, "b").unwrap();
        let w = BoardWatcher::default();
        let (tx, rx) = mpsc::channel::<Changed>();
        let tx2 = tx.clone();
        w.watch_with(a.to_str().unwrap(), 3, move |c| { let _ = tx.send(c); }).unwrap();
        std::thread::sleep(Duration::from_millis(150));
        std::fs::write(&a, "a2").unwrap();
        assert_eq!(rx.recv_timeout(Duration::from_secs(3)).unwrap().gen, 3);
        w.watch_with(b.to_str().unwrap(), 4, move |c| { let _ = tx2.send(c); }).unwrap();
        std::thread::sleep(Duration::from_millis(150));
        std::fs::write(&b, "b2").unwrap();
        assert_eq!(rx.recv_timeout(Duration::from_secs(3)).unwrap().gen, 4);
        w.stop();
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn start_watch_refuses_an_invalid_path() {
        assert!(start_watch("/definitely/not/here.kicad_pcb", Duration::from_millis(10), || {}).is_err());
    }
}
