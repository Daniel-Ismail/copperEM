mod close;
mod kicad;
mod proc;
#[cfg(test)]
mod helper_line;
mod image;
#[cfg(windows)]
mod job;
mod notices;
mod package;
mod report;
mod watch;
mod window_mode;

use std::sync::Arc;

use close::CloseGuard;
use kicad::{HandoffState, Link};
use proc::Engine;
use tauri::{Manager, RunEvent, WindowEvent};
use watch::BoardWatcher;

pub fn run() {
    // Windows: the app and everything it starts (the engine, the KiCad link and their children) die
    // with the app, even after a crash. The job lives until the process ends; the OS closes the handle then.
    // A failure is reported to the solver log (through the engine's log relay) as well as stderr.
    let engine = Engine::default();
    #[cfg(windows)]
    let _job = match job::KillOnCloseJob::for_current_process() {
        Ok(job) => Some(job),
        Err(e) => {
            eprintln!("CopperEM: could not create the process job: {e}");
            engine.0.note(format!("WARN could not create the process job, so a crash of the app can leave the engine running: {e}"));
            None
        }
    };

    let mut builder = tauri::Builder::default();
    // Single instance first (the plugin's docs: a second start must hand over before anything else runs). A second start
    // (KiCad's Open in CopperEM button while CopperEM is open) passes its arguments to this window and exits. On Linux the
    // plugin needs a D-Bus session bus; without one CopperEM runs without it.
    if kicad::single_instance_supported() {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| kicad::on_second_instance(app, &argv)));
    } else {
        eprintln!("CopperEM: no D-Bus session bus, so single instance is off (another start opens another window)");
    }
    let app = builder
        // The shell plugin is used from Rust only (it spawns the sidecar): no webview permission refers to it.
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(engine)
        .manage(Link::default())
        .manage(HandoffState::default())
        .manage(BoardWatcher::default())
        .manage(CloseGuard::default())
        .manage(Arc::new(report::ReportGuard::default()))
        // KiCad's button started this app: take over the hand-off (the webview picks it up with kicad_handoff_take).
        .setup(|app| {
            kicad::sweep_at_startup(app.handle());
            kicad::on_startup(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            proc::engine_start,
            proc::engine_send,
            proc::engine_restart,
            kicad::link_start,
            kicad::link_send,
            kicad::link_stop,
            kicad::kicad_handoff_take,
            kicad::kicad_plugin_status,
            kicad::kicad_plugin_install,
            kicad::kicad_plugin_remove,
            watch::watch_board,
            watch::unwatch_board,
            close::set_dirty,
            close::close_window,
            report::print_report,
            image::save_png,
            window_mode::window_mode,
            notices::third_party_notices
        ])
        // The engine is not started here: the frontend starts it (`engine_start`) once its listeners are attached, so a
        // spawn error and the engine's first output reach the solver log instead of being lost. The same for the link.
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
                    window.state::<Engine>().0.kill();
                    window.state::<Link>().0.kill();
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
            handle.state::<Engine>().0.kill();
            handle.state::<Link>().0.kill();
            handle.state::<BoardWatcher>().stop();
        }
    });
}
