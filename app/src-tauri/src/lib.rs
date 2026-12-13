mod engine;
mod report;
mod watch;

use std::sync::Arc;

use engine::Engine;
use tauri::{Manager, RunEvent, WindowEvent};
use watch::BoardWatcher;

pub fn run() {
    let app = tauri::Builder::default()
        // The shell plugin is used from Rust only (it spawns the sidecar): no webview permission refers to it.
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(Engine::default())
        .manage(BoardWatcher::default())
        .manage(Arc::new(report::ReportGuard::default()))
        .invoke_handler(tauri::generate_handler![
            engine::engine_start,
            engine::engine_send,
            engine::engine_restart,
            watch::watch_board,
            watch::unwatch_board,
            report::print_report
        ])
        // The engine is not started here: the frontend starts it (`engine_start`) once its listeners are attached, so a
        // spawn error and the engine's first output reach the solver log instead of being lost.
        .on_window_event(|window, event| {
            if window.label() == "main" {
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
