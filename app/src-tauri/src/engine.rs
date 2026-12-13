//! The engine sidecar (`emsolver serve`, JSON-RPC over stdio) as a child process owned by the shell.
//!
//! Events to the UI: every stdout line is `engine://line` (String), every stderr line `engine://log` (String), the exit
//! `engine://exit {code}`. Commands: `engine_send` (one line to stdin) and `engine_restart`.
//!
//! Each spawn gets a generation number. Events of a process that has been superseded (killed by a restart or at shutdown)
//! are dropped, so the late exit of an old engine can never close the new engine's transport.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

/// Name of the bundled sidecar: `bundle.externalBin` is `binaries/emsolver`, the bundler installs it next to the app binary.
const SIDECAR: &str = "emsolver";
/// Environment variable that replaces the sidecar with another command line (debug builds only).
pub const DEV_CMD_VAR: &str = "EMSOLVER_DEV_CMD";

#[derive(Serialize, Clone)]
struct ExitPayload {
    code: Option<i32>,
}

/// A running engine: the child and the generation its events carry.
pub struct EngineProcess {
    child: CommandChild,
}

/// Managed state: the current engine (if any) and the generation counter shared with the event tasks.
#[derive(Default)]
pub struct Engine {
    process: Mutex<Option<EngineProcess>>,
    generation: Arc<AtomicU64>,
}

/// Splits the `EMSOLVER_DEV_CMD` line into program and arguments. Single and double quotes group words; backslashes are
/// literal (Windows paths). `None` when the variable is unset or blank.
pub fn dev_command(var: Option<&str>) -> Option<(String, Vec<String>)> {
    let mut words: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut in_word = false;
    let mut quote: Option<char> = None;
    for c in var?.chars() {
        match quote {
            Some(q) if c == q => quote = None,
            Some(_) => cur.push(c),
            None if c == '"' || c == '\'' => { quote = Some(c); in_word = true }
            None if c.is_whitespace() => {
                if in_word { words.push(std::mem::take(&mut cur)); in_word = false }
            }
            None => { cur.push(c); in_word = true }
        }
    }
    if in_word { words.push(cur) }
    let mut it = words.into_iter();
    let program = it.next()?;
    Some((program, it.collect()))
}

/// The dev override, honoured in debug builds only: a release build always runs the bundled sidecar.
fn dev_override() -> Option<(String, Vec<String>)> {
    if cfg!(debug_assertions) {
        dev_command(std::env::var(DEV_CMD_VAR).ok().as_deref())
    } else {
        None
    }
}

impl EngineProcess {
    /// Starts the engine and the task that turns its output into events.
    pub fn spawn(app: &AppHandle) -> Result<EngineProcess, String> {
        let shell = app.shell();
        let command = match dev_override() {
            Some((program, args)) => shell.command(program).args(args),
            None => shell.sidecar(SIDECAR).map_err(|e| format!("engine sidecar not found: {e}"))?.arg("serve"),
        };
        // The whole process group is killed with the engine: a one-file PyInstaller binary runs the engine as a child
        // of its bootloader, which would otherwise be left behind.
        let (mut rx, child) = command
            .set_process_group(true)
            .kill_on_drop(true)
            .spawn()
            .map_err(|e| format!("cannot start the engine: {e}"))?;

        let state = app.state::<Engine>();
        let generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let current = state.generation.clone();
        let handle = app.clone();
        tauri::async_runtime::spawn(async move {
            let live = || current.load(Ordering::SeqCst) == generation;
            while let Some(event) = rx.recv().await {
                if !live() { break }
                let _ = match event {
                    CommandEvent::Stdout(b) => handle.emit("engine://line", String::from_utf8_lossy(&b).into_owned()),
                    CommandEvent::Stderr(b) => handle.emit("engine://log", String::from_utf8_lossy(&b).into_owned()),
                    CommandEvent::Error(e) => handle.emit("engine://log", format!("ERROR engine process: {e}")),
                    CommandEvent::Terminated(p) => handle.emit("engine://exit", ExitPayload { code: p.code }),
                    _ => Ok(()),
                };
            }
        });
        Ok(EngineProcess { child })
    }
}

impl Engine {
    /// Replaces the running engine (if any) with a freshly spawned one.
    pub fn restart(&self, app: &AppHandle) -> Result<(), String> {
        self.kill();
        let process = EngineProcess::spawn(app)?;
        *self.process.lock().map_err(|e| e.to_string())? = Some(process);
        Ok(())
    }

    /// Kills the engine and silences its events. Safe to call when none is running.
    pub fn kill(&self) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        let old = self.process.lock().ok().and_then(|mut p| p.take());
        if let Some(p) = old {
            let _ = p.child.kill();
        }
    }

    pub fn send(&self, line: &str) -> Result<(), String> {
        let mut guard = self.process.lock().map_err(|e| e.to_string())?;
        let p = guard.as_mut().ok_or_else(|| "engine is not running".to_string())?;
        p.child.write(format!("{line}\n").as_bytes()).map_err(|e| format!("engine write failed: {e}"))
    }
}

#[tauri::command]
pub fn engine_send(state: tauri::State<'_, Engine>, line: String) -> Result<(), String> {
    state.send(&line)
}

#[tauri::command]
pub fn engine_restart(app: AppHandle, state: tauri::State<'_, Engine>) -> Result<(), String> {
    state.restart(&app)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dev_command_splits_quoted_args() {
        assert_eq!(
            dev_command(Some(r#""/p a/python" -m emsolver serve"#)),
            Some(("/p a/python".into(), vec!["-m".into(), "emsolver".into(), "serve".into()]))
        );
        assert_eq!(dev_command(None), None);
        assert_eq!(dev_command(Some("  ")), None);
    }

    #[test]
    fn dev_command_keeps_backslashes_single_quotes_and_empty_args() {
        assert_eq!(
            dev_command(Some(r"C:\py\python.exe -c 'print(1)' ''")),
            Some((r"C:\py\python.exe".into(), vec!["-c".into(), "print(1)".into(), "".into()]))
        );
        assert_eq!(dev_command(Some("a   b")), Some(("a".into(), vec!["b".into()])));
    }

    #[test]
    fn send_without_an_engine_is_an_error() {
        assert_eq!(Engine::default().send("{}"), Err("engine is not running".to_string()));
    }

    #[test]
    fn kill_without_an_engine_is_harmless_and_silences_old_events() {
        let e = Engine::default();
        e.kill();
        assert_eq!(e.generation.load(Ordering::SeqCst), 1);
    }
}
