mod engine;

use engine::Engine;
use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_fs::FsExt;

/// Grants the fs plugin's watch commands access to the folder of the board file the open project refers to. A board picked
/// in a dialog is already in scope; one named inside a project file is not. The grant is for that one folder, not its
/// children, and the fs capability still allows only watch and read.
#[tauri::command]
fn allow_watch(app: AppHandle, path: String) -> Result<(), String> {
    let p = std::path::Path::new(&path);
    if !p.is_absolute() {
        return Err("watch path must be absolute".into());
    }
    let dir = p.parent().ok_or("watch path has no folder")?;
    app.fs_scope().allow_directory(dir, false).map_err(|e| e.to_string())
}

/// Opens the exported HTML report in its own `report` window and prints it: the print dialog's "Save as PDF" printer
/// gives the PDF. The window has no capabilities (the report is a plain page).
#[tauri::command]
async fn print_report(app: AppHandle, path: String) -> Result<(), String> {
    let url = url::Url::from_file_path(&path).map_err(|_| "report path must be absolute".to_string())?;
    if let Some(w) = app.get_webview_window("report") {
        w.navigate(url).map_err(|e| e.to_string())?;
        return w.set_focus().map_err(|e| e.to_string());
    }
    WebviewWindowBuilder::new(&app, "report", WebviewUrl::External(url))
        .title("CopperEM report")
        .inner_size(960.0, 1100.0)
        .on_page_load(|w, payload| {
            if payload.event() == PageLoadEvent::Finished {
                let _ = w.eval("window.print()");
            }
        })
        .build()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .manage(Engine::default())
        .invoke_handler(tauri::generate_handler![
            engine::engine_send,
            engine::engine_restart,
            allow_watch,
            print_report
        ])
        .setup(|app| {
            // A failed start is not fatal: the UI's first engine.version times out or its send fails, and the status
            // bar offers Restart.
            if let Err(e) = app.state::<Engine>().restart(app.handle()) {
                eprintln!("engine: {e}");
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed = event {
                    window.state::<Engine>().kill();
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
        }
    });
}

