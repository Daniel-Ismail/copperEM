mod close;
mod engine;
#[cfg(test)]
mod helper_line;
mod image;
#[cfg(windows)]
mod job;
mod notices;
mod report;
mod watch;

use std::sync::Arc;

use close::CloseGuard;
use engine::Engine;
use tauri::{Manager, RunEvent, WindowEvent};
use watch::BoardWatcher;

pub fn run() {
    // Windows: the app and everything it starts (the engine and the PyInstaller bootloader's child) die with the app, even
    // after a crash. The job lives until the process ends; the OS closes the handle then.
    // A failure is reported to the solver log (through the engine's log relay) as well as stderr.
    let engine = Engine::default();
    #[cfg(windows)]
    let _job = match job::KillOnCloseJob::for_current_process() {
        Ok(job) => Some(job),
        Err(e) => {
            eprintln!("CopperEM: could not create the process job: {e}");
            engine.note(format!("WARN could not create the process job, so a crash of the app can leave the engine running: {e}"));
            None
        }
    };

    let app = tauri::Builder::default()
        // The shell plugin is used from Rust only (it spawns the sidecar): no webview permission refers to it.
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(engine)
        .manage(BoardWatcher::default())
        .manage(CloseGuard::default())
        .manage(Arc::new(report::ReportGuard::default()))
        .invoke_handler(tauri::generate_handler![
            engine::engine_start,
            engine::engine_send,
            engine::engine_restart,
            watch::watch_board,
            watch::unwatch_board,
            close::set_dirty,
            close::close_window,
            report::print_report,
            image::save_png,
            notices::third_party_notices
        ])
        // The engine is not started here: the frontend starts it (`engine_start`) once its listeners are attached, so a
        // spawn error and the engine's first output reach the solver log instead of being lost.
        .on_window_event(|window, event| {
            if window.label() == "main" {
                // I7: with unsaved changes the close is held back and the webview asks Save / Discard / Cancel first
                if let WindowEvent::CloseRequested { api, .. } = event {
                    if close::intercept(window) {
                        api.prevent_close();
                        return;
                    }
                }
                if let WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed = event {
                    window.state::<Engine>().kill();
                    window.state::<BoardWatcher>().stop();
                    if matches!(event, WindowEvent::Destroyed) {
                        window.app_handle().exit(0);
                    }
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building the CopperEM application");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            handle.state::<Engine>().kill();
            handle.state::<BoardWatcher>().stop();
        }
    });
}
