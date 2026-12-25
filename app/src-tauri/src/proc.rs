//! Child processes owned by the shell that speak JSON-RPC over stdio: the engine sidecar (`emsolver serve`) and the KiCad
//! link (`emsolver link`, the same sidecar binary). Each is a `ChildProc` with its own name, slot and generations, so a
//! link that fails to start, crashes or hangs never touches the engine.
//!
//! Every spawn gets a generation number (1, 2, ...) and the `tauri::ipc::Channel` its transport passed in: every event of
//! that generation goes through it, in order: `{kind: "line", gen, line}` for each stdout line (a line of RAW_LINE_MIN bytes
//! or more is sent as its raw UTF-8 bytes instead), `{kind: "log", gen, line}` for each stderr line and
//! `{kind: "exit", gen, code}` when the process ends (`code` null and a `reason` when the plugin could not wait for it).
//! Line endings are trimmed and empty lines dropped. Engine commands: `engine_start(channel)` and `engine_restart(channel)`
//! (both replace any running engine and return the new generation; a spawn failure is an error reading
//! `Engine could not start: <reason>`) and `engine_send(gen, line)`, which rejects any generation but the live one. The
//! link's commands (`link_start`, `link_send`, `link_stop`, in `kicad.rs`) work the same way; its spawn error reads
//! `KiCad link could not start: <reason>`.
//!
//! The channel exists before the process starts, so no startup output is lost. (The events are named `engine://line`,
//! `engine://log` and `engine://exit` inside the shell for every process; `to_body` turns the name into `kind`.)
//!
//! The running child lives in a slot. Signals go only to a live process: spawned and no `Terminated` seen for its
//! generation. `Live` is the one place that decides (explicit kill, replacement, drop and app exit all end there), and
//! once `Terminated` has arrived it never signals again, because the pid / process group id may have been reused. The
//! plugin reports `Terminated` only after the output pipes drained, so a surviving member of a PyInstaller bootloader's
//! group (which inherits those pipes) cannot exist at that point.
//!
//! Writes go through a writer thread fed by a bounded channel, and the kill path uses its own handle (the pid captured at
//! spawn), so killing never waits on a write blocked on a hung process with a full stdin pipe.
//!
//! Both processes die with the app: the window close and app exit kill them (`lib.rs`), and on Windows they are members
//! of the app's kill-on-close job (`job.rs`) from their creation.

use std::path::{Path, PathBuf};
use std::sync::mpsc::{sync_channel, SyncSender, TrySendError};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::path::BaseDirectory;
use tauri::{AppHandle, Manager};
use tauri_plugin_shell::process::{Command, CommandEvent};
use tauri_plugin_shell::ShellExt;
use tauri::async_runtime::Receiver;

/// The frozen engine inside the app's resources: the bundle maps `binaries/engine/` (engine/packaging/build_sidecar.py) to
/// `engine/`. It is a folder, not one file, so the LGPL libraries in it stay replaceable (R55).
pub const SIDECAR: &str = if cfg!(windows) { "engine/emsolver.exe" } else { "engine/emsolver" };
/// Environment variable that replaces the sidecar with another command line (debug builds only).
pub const DEV_CMD_VAR: &str = "EMSOLVER_DEV_CMD";

/// What a process is called: `name` starts a sentence (`Engine could not start: …`), `noun` stands inside one
/// (`engine is not running`).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ProcName {
    pub name: &'static str,
    pub noun: &'static str,
}

/// The engine sidecar, `emsolver serve`.
pub const ENGINE: ProcName = ProcName { name: "Engine", noun: "engine" };
/// The KiCad link, `emsolver link`.
pub const LINK: ProcName = ProcName { name: "KiCad link", noun: "KiCad link" };

/// Where events go: the app handle in the shell, a recorder in tests.
pub type Emit = Arc<dyn Fn(&str, serde_json::Value) + Send + Sync>;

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

/// `<name> could not start: <reason>`.
pub fn spawn_error(name: &str, reason: impl std::fmt::Display) -> String {
    format!("{name} could not start: {reason}")
}

/// One output line without its line ending (`\n`, `\r\n` or a lone `\r`); `None` for an empty line.
pub fn clean_line(bytes: &[u8]) -> Option<String> {
    let s = String::from_utf8_lossy(bytes);
    let s = s.trim_end_matches(['\r', '\n']);
    (!s.is_empty()).then(|| s.to_string())
}

/// Stdout lines this long or longer reach the webview as their own UTF-8 bytes (a raw channel message, fetched over the
/// IPC protocol) instead of a JSON message evaluated as a script. A dc.result of an 8-layer 100 x 100 mm board is ~31 MB and
/// a board.geometry layer of a large board ~40 MB: as script source they stalled the webview and doubled the app's memory
/// (R66 measurements in the final fix report). Every message of a generation goes through its one channel, so a big line
/// and the small messages around it (progress, exit) arrive in order.
pub const RAW_LINE_MIN: usize = 64 * 1024;

/// One process event as a channel message: `{kind, gen, ...}` JSON (`kind` = line | log | exit), or the raw bytes of a
/// stdout line of at least RAW_LINE_MIN bytes.
pub fn to_body(name: &str, payload: Value) -> InvokeResponseBody {
    let kind = name.strip_prefix("engine://").unwrap_or(name);
    let Value::Object(mut m) = payload else { return InvokeResponseBody::Json(payload.to_string()) };
    if kind == "line" {
        if let Some(Value::String(line)) = m.remove("line") {
            if line.len() >= RAW_LINE_MIN {
                return InvokeResponseBody::Raw(line.into_bytes());
            }
            m.insert("line".into(), Value::String(line));
        }
    }
    m.insert("kind".into(), Value::String(kind.into()));
    InvokeResponseBody::Json(Value::Object(m).to_string())
}

/// The events of one generation, sent through the channel its transport passed to the start command.
pub fn channel_emit(channel: Channel<InvokeResponseBody>) -> Emit {
    Arc::new(move |name, payload| { let _ = channel.send(to_body(name, payload)); })
}

/// Sends the kill signal to a pid / process group id.
pub type Signal = Arc<dyn Fn(u32) + Send + Sync>;

/// The platform's kill: SIGKILL to the process group (whatever the engine started dies with it), or
/// the whole process tree on Windows.
fn platform_signal() -> Signal {
    Arc::new(|pid| {
        #[cfg(unix)]
        unsafe { libc::killpg(pid as libc::pid_t, libc::SIGKILL); }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            use std::process::Stdio;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            // The absolute path: a bare "taskkill" would be searched for in the current directory and on PATH.
            let root = std::env::var_os("SystemRoot").unwrap_or_else(|| "C:\\Windows".into());
            let exe = std::path::Path::new(&root).join("System32").join("taskkill.exe");
            let _ = std::process::Command::new(exe)
                .args(["/PID", &pid.to_string(), "/T", "/F"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(CREATE_NO_WINDOW)
                .status();
        }
    })
}

#[derive(PartialEq)]
enum Phase { Alive, Killed, Ended }

/// The kill handle of one spawned process. Independent of the stdin writer, so it never waits on a write.
struct Live {
    pid: u32,
    phase: Mutex<Phase>,
    signal: Signal,
}

impl Live {
    /// Signals the process if it is still live; at most once, never after `ended`.
    fn kill(&self) {
        let Ok(mut phase) = self.phase.lock() else { return };
        if *phase == Phase::Alive {
            *phase = Phase::Killed;
            (self.signal)(self.pid);
        }
    }

    /// `Terminated` was received: no signal is sent from here on.
    fn ended(&self) {
        if let Ok(mut phase) = self.phase.lock() { *phase = Phase::Ended }
    }
}

/// The running child: its kill handle and the queue to its writer thread.
struct Slot {
    gen: u64,
    live: Arc<Live>,
    stdin: SyncSender<Vec<u8>>,
}

impl Drop for Slot {
    /// Leaving the slot (replaced, killed, retired, app exit) kills a live process and does nothing for an ended one.
    fn drop(&mut self) { self.live.kill() }
}

/// Lines waiting for the process's stdin. A full queue means the process has stopped reading.
const WRITE_QUEUE: usize = 1024;

struct Inner {
    who: ProcName,
    slot: Mutex<Option<Slot>>,
    last_gen: AtomicU64,
    signal: Signal,
    /// Lines produced before any process exists (the process job failing at start-up): logged with the next generation.
    notes: Mutex<Vec<String>>,
}

impl Inner {
    /// The live generation's process ended: empties its slot (a superseded generation's end leaves the slot alone).
    fn retire(&self, gen: u64) {
        let Ok(mut slot) = self.slot.lock() else { return };
        if slot.as_ref().is_some_and(|s| s.gen == gen) { slot.take(); }
    }
}

/// One managed child process (the engine or the link), if running.
#[derive(Clone)]
pub struct ChildProc {
    inner: Arc<Inner>,
}

/// Managed state: the engine.
#[derive(Clone)]
pub struct Engine(pub ChildProc);

impl Default for Engine {
    fn default() -> Self { Engine(ChildProc::new(ENGINE)) }
}

/// One plugin event of generation `gen`. Returns true when the generation is over (nothing more is to be read).
fn handle_event(event: CommandEvent, gen: u64, live: &Live, inner: &Inner, emit: &Emit) -> bool {
    match event {
        CommandEvent::Stdout(b) => if let Some(line) = clean_line(&b) { emit("engine://line", json!({ "gen": gen, "line": line })) },
        CommandEvent::Stderr(b) => if let Some(line) = clean_line(&b) { emit("engine://log", json!({ "gen": gen, "line": line })) },
        // The plugin sends Error and no Terminated when it could not wait for the process (or read its output). The process
        // was not reaped, so its pid cannot have been reused: kill it once (only while Alive), mark it ended, and report
        // the exit so the UI shows "Engine stopped" with Restart.
        CommandEvent::Error(e) => {
            live.kill();
            live.ended();
            inner.retire(gen);
            let reason = format!("{} process error: {e}", inner.who.noun);
            emit("engine://exit", json!({ "gen": gen, "code": null, "reason": reason }));
            return true;
        }
        CommandEvent::Terminated(p) => {
            live.ended(); // first: from here on nothing signals this pid, whatever calls kill
            inner.retire(gen); // before the event: by the time the UI hears of the exit, the slot is empty
            emit("engine://exit", json!({ "gen": gen, "code": p.code }));
            return true;
        }
        _ => {}
    }
    false
}

async fn pump(mut rx: Receiver<CommandEvent>, gen: u64, live: Arc<Live>, inner: Arc<Inner>, emit: Emit) {
    while let Some(event) = rx.recv().await {
        if handle_event(event, gen, &live, &inner, &emit) { break }
    }
}

impl ChildProc {
    pub fn new(who: ProcName) -> Self { Self::with_signal(who, platform_signal()) }

    pub fn with_signal(who: ProcName, signal: Signal) -> Self {
        let inner = Inner { who, slot: Mutex::new(None), last_gen: AtomicU64::new(0), signal, notes: Mutex::new(Vec::new()) };
        ChildProc { inner: Arc::new(inner) }
    }

    /// Queues a line for the solver log. It is emitted as `engine://log` when the next process starts, because the log
    /// events carry a generation and the UI listens only once it has asked for a process.
    #[cfg(any(windows, test))] // only the Windows job set-up queues notes
    pub fn note(&self, line: impl Into<String>) {
        if let Ok(mut notes) = self.inner.notes.lock() { notes.push(line.into()) }
    }

    /// Replaces the running process (if any) with `command`, spawned in its own process group. Returns the new generation.
    pub fn start_with(&self, command: Command, emit: Emit) -> Result<u64, String> {
        let who = self.inner.who;
        // The lock is held across the spawn so the exit of a very short-lived process cannot be processed before its slot exists.
        let mut slot = self.inner.slot.lock().map_err(|e| spawn_error(who.name, e))?;
        drop(slot.take()); // kills the old process if it is still live
        // No kill_on_drop: the plugin would signal the group on drop even after the process ended. `Live` decides instead.
        let (rx, mut child) = command.set_process_group(true).spawn().map_err(|e| spawn_error(who.name, e))?;
        let gen = self.inner.last_gen.fetch_add(1, Ordering::SeqCst) + 1;
        let live = Arc::new(Live { pid: child.pid(), phase: Mutex::new(Phase::Alive), signal: self.inner.signal.clone() });
        let (stdin, queue) = sync_channel::<Vec<u8>>(WRITE_QUEUE);
        let log = emit.clone();
        // The writer owns the child's stdin. It may block on a hung process; nothing else waits for it. Killing the
        // process breaks the pipe and ends it; a retired slot closes the queue.
        std::thread::spawn(move || {
            while let Ok(bytes) = queue.recv() {
                if let Err(e) = child.write(&bytes) {
                    log("engine://log", json!({ "gen": gen, "line": format!("ERROR {} write failed: {e}", who.noun) }));
                    break;
                }
            }
        });
        *slot = Some(Slot { gen, live: live.clone(), stdin });
        let notes = self.inner.notes.lock().map(|mut n| std::mem::take(&mut *n)).unwrap_or_default();
        for line in notes { emit("engine://log", json!({ "gen": gen, "line": line })) }
        tauri::async_runtime::spawn(pump(rx, gen, live, self.inner.clone(), emit));
        Ok(gen)
    }

    /// Kills the process without waiting for anything. Safe to call when none is running or after it ended.
    pub fn kill(&self) {
        let old = self.inner.slot.lock().ok().and_then(|mut s| s.take());
        drop(old);
    }

    /// Queues one line for the live process's stdin. Never blocks. Any generation but the live one is rejected.
    pub fn send(&self, gen: u64, line: &str) -> Result<(), String> {
        let noun = self.inner.who.noun;
        let slot = self.inner.slot.lock().map_err(|e| e.to_string())?;
        match slot.as_ref() {
            None => Err(format!("{noun} is not running")),
            Some(s) if s.gen != gen => Err(format!("stale {noun} generation {gen} (current {})", s.gen)),
            Some(s) => s.stdin.try_send(format!("{line}\n").into_bytes()).map_err(|e| match e {
                TrySendError::Full(_) => format!("{noun} is not reading its input"),
                TrySendError::Disconnected(_) => format!("{noun} is not running"),
            }),
        }
    }

    #[cfg(test)]
    pub(crate) fn live_gen(&self) -> Option<u64> {
        self.inner.slot.lock().ok().and_then(|s| s.as_ref().map(|s| s.gen))
    }
}

/// The sidecar (or, in debug builds, the `EMSOLVER_DEV_CMD` override) with `subcommand`; spawn errors name `who`.
pub fn sidecar_command(app: &AppHandle, who: ProcName, subcommand: &str) -> Result<Command, String> {
    let shell = app.shell();
    Ok(match dev_override() {
        // The override replaces the whole command line of the engine only: the link always runs the sidecar.
        Some((program, args)) if who == ENGINE => shell.command(program).args(args),
        _ => {
            let path = app.path().resolve(SIDECAR, BaseDirectory::Resource).map_err(|e| spawn_error(who.name, format!("sidecar not found: {e}")))?;
            shell.command(sidecar_file(&path).map_err(|e| spawn_error(who.name, e))?).arg(subcommand)
        }
    })
}

/// The engine's executable as a plain path (no `\\?\` prefix, which the PyInstaller bootloader does not expect), or an
/// error that names the missing file: a damaged installation then says so instead of failing with a bare OS error.
fn sidecar_file(path: &Path) -> Result<PathBuf, String> {
    if !path.is_file() {
        return Err(format!("{} is missing; reinstall CopperEM (portable version: extract the whole zip)", path.display()));
    }
    Ok(dunce::simplified(path).to_path_buf())
}

impl Engine {
    /// Starts the bundled sidecar (or the debug override) as the new engine; its output goes to `channel`.
    pub fn start(&self, app: &AppHandle, channel: Channel<InvokeResponseBody>) -> Result<u64, String> {
        self.0.start_with(sidecar_command(app, ENGINE, "serve")?, channel_emit(channel))
    }
}

#[tauri::command]
pub async fn engine_start(app: AppHandle, state: tauri::State<'_, Engine>, channel: Channel<InvokeResponseBody>) -> Result<u64, String> {
    state.start(&app, channel)
}

#[tauri::command]
pub async fn engine_restart(app: AppHandle, state: tauri::State<'_, Engine>, channel: Channel<InvokeResponseBody>) -> Result<u64, String> {
    state.start(&app, channel)
}

#[tauri::command]
pub fn engine_send(state: tauri::State<'_, Engine>, gen: u64, line: String) -> Result<(), String> {
    state.0.send(gen, &line)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;
    use std::time::Duration;
    use tauri_plugin_shell::process::Command;

    /// A command built the way the app builds one (through the shell plugin), in a headless mock app.
    fn command(program: &str) -> Command {
        let app = tauri::test::mock_builder()
            .plugin(tauri_plugin_shell::init())
            .build(tauri::test::mock_context(tauri::test::noop_assets()))
            .unwrap();
        app.shell().command(program)
    }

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
    fn clean_line_trims_line_endings_and_skips_empty_lines() {
        assert_eq!(clean_line(b"{\"id\":1}\n"), Some("{\"id\":1}".to_string()));
        assert_eq!(clean_line(b"{\"id\":1}\r\n"), Some("{\"id\":1}".to_string()));
        assert_eq!(clean_line(b"a\r"), Some("a".to_string()));
        assert_eq!(clean_line(b"\n"), None);
        assert_eq!(clean_line(b"\r\n"), None);
        assert_eq!(clean_line(b"\r"), None);
        assert_eq!(clean_line(b""), None);
        assert_eq!(clean_line(b"  keep leading\n"), Some("  keep leading".to_string()));
        assert_eq!(clean_line(&[0xff, b'x', b'\n']), Some("\u{fffd}x".to_string()));
    }

    #[test]
    fn channel_messages_are_json_for_small_output_and_raw_bytes_for_big_lines() {
        let json_of = |b: InvokeResponseBody| match b {
            InvokeResponseBody::Json(s) => serde_json::from_str::<serde_json::Value>(&s).unwrap(),
            InvokeResponseBody::Raw(_) => panic!("expected a JSON message"),
        };
        assert_eq!(json_of(to_body("engine://line", json!({ "gen": 3, "line": "{\"id\":1}" }))),
                   json!({ "kind": "line", "gen": 3, "line": "{\"id\":1}" }));
        assert_eq!(json_of(to_body("engine://log", json!({ "gen": 3, "line": "err" }))), json!({ "kind": "log", "gen": 3, "line": "err" }));
        assert_eq!(json_of(to_body("engine://exit", json!({ "gen": 3, "code": null, "reason": "r" }))),
                   json!({ "kind": "exit", "gen": 3, "code": null, "reason": "r" }));
        // a line just under the threshold is still a JSON message; at the threshold it is the line's own bytes
        let under = "y".repeat(RAW_LINE_MIN - 1);
        assert_eq!(json_of(to_body("engine://line", json!({ "gen": 3, "line": under.clone() })))["line"], json!(under));
        let big = format!("{{\"id\":7,\"result\":\"{}\"}}", "z".repeat(RAW_LINE_MIN));
        match to_body("engine://line", json!({ "gen": 3, "line": big.clone() })) {
            InvokeResponseBody::Raw(bytes) => assert_eq!(bytes, big.into_bytes()),
            InvokeResponseBody::Json(_) => panic!("a big line must not go through JSON (and the webview's script eval)"),
        }
    }

    #[test]
    fn a_missing_engine_file_is_named_in_the_error() {
        let exe = std::env::current_exe().unwrap();
        assert!(sidecar_file(&exe).unwrap().is_file());
        let gone = exe.with_file_name("no-such-engine");
        let err = sidecar_file(&gone).unwrap_err();
        assert!(err.contains("no-such-engine") && err.contains("reinstall CopperEM"), "{err}");
        assert!(sidecar_file(exe.parent().unwrap()).is_err(), "a folder is not the engine");
    }

    #[test]
    fn spawn_errors_read_as_a_sentence() {
        assert_eq!(spawn_error("Engine", "no such file"), "Engine could not start: no such file");
    }

    /// Collects the events of one test engine. (Most engine tests spawn `sh`: Unix only.)
    #[cfg_attr(windows, allow(dead_code))]
    struct Events(mpsc::Receiver<(String, serde_json::Value)>);
    fn recorder() -> (Emit, Events) {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let emit: Emit = Arc::new(move |name, payload| { let _ = tx.lock().unwrap().send((name.to_string(), payload)); });
        (emit, Events(rx))
    }
    #[cfg_attr(windows, allow(dead_code))]
    impl Events {
        /// Everything up to and including the exit event: (lines, logs, exit payload).
        fn until_exit(&self) -> (Vec<serde_json::Value>, Vec<serde_json::Value>, serde_json::Value) {
            let (mut lines, mut logs) = (vec![], vec![]);
            loop {
                let (name, p) = self.0.recv_timeout(Duration::from_secs(10)).expect("an engine event");
                match name.as_str() {
                    "engine://line" => lines.push(p),
                    "engine://log" => logs.push(p),
                    "engine://exit" => return (lines, logs, p),
                    other => panic!("unexpected event {other}"),
                }
            }
        }
        fn next(&self) -> (String, serde_json::Value) { self.0.recv_timeout(Duration::from_secs(10)).expect("an engine event") }
    }
    #[cfg(unix)]
    fn sh(script: &str) -> Command { command("sh").args(["-c", script]) }

    #[cfg(unix)]
    #[test]
    fn a_process_that_exits_clears_the_slot_and_reports_its_code() {
        let engine = ChildProc::new(ENGINE);
        let (emit, ev) = recorder();
        let gen = engine.start_with(sh("exit 3"), emit).unwrap();
        let (_, _, exit) = ev.until_exit();
        assert_eq!(exit, serde_json::json!({ "gen": gen, "code": 3 }));
        // the event is emitted after the slot is cleared: nothing is left to signal, ever
        assert_eq!(engine.live_gen(), None);
        assert_eq!(engine.send(gen, "{}"), Err("engine is not running".to_string()));
        engine.kill(); // harmless: no process, no signal
        assert_eq!(engine.live_gen(), None);
    }

    #[cfg(unix)]
    #[test]
    fn output_lines_carry_the_generation_and_lose_their_line_endings() {
        let engine = ChildProc::new(ENGINE);
        let (emit, ev) = recorder();
        let gen = engine.start_with(sh(r#"printf 'a\r\n\r\nb\n\n'; echo err >&2"#), emit).unwrap();
        let (lines, logs, exit) = ev.until_exit();
        assert_eq!(lines, vec![serde_json::json!({ "gen": gen, "line": "a" }), serde_json::json!({ "gen": gen, "line": "b" })]);
        assert_eq!(logs, vec![serde_json::json!({ "gen": gen, "line": "err" })]);
        assert_eq!(exit["code"], 0);
    }

    #[cfg(unix)]
    fn gone(pid: i32) -> bool {
        // a killed orphan can linger as a zombie when nothing reaps it (containers): treat Z as gone
        match std::fs::read_to_string(format!("/proc/{pid}/stat")) {
            Err(_) => true,
            Ok(s) => s.rsplit(')').next().is_some_and(|t| t.trim_start().starts_with('Z')),
        }
    }

    #[cfg(unix)]
    #[test]
    fn send_checks_the_generation_and_restart_supersedes_the_old_engine() {
        let engine = ChildProc::new(ENGINE);
        let (emit, ev) = recorder();
        let g1 = engine.start_with(sh("cat"), emit.clone()).unwrap();
        assert_eq!(engine.live_gen(), Some(g1));
        engine.send(g1, "hello").unwrap();
        assert_eq!(ev.next(), ("engine://line".to_string(), serde_json::json!({ "gen": g1, "line": "hello" })));
        assert!(engine.send(g1 + 1, "x").unwrap_err().contains("stale"));

        let g2 = engine.start_with(sh("cat"), emit).unwrap();
        assert_eq!(g2, g1 + 1);
        assert!(engine.send(g1, "late").unwrap_err().contains("stale"), "the old generation is rejected");
        engine.send(g2, "again").unwrap();
        // the old engine's exit is reported with its own generation, never as the new one's (order against the echo is free)
        let both = [ev.next(), ev.next()];
        assert!(both.contains(&("engine://exit".to_string(), serde_json::json!({ "gen": g1, "code": null }))), "{both:?}");
        assert!(both.contains(&("engine://line".to_string(), serde_json::json!({ "gen": g2, "line": "again" }))), "{both:?}");
        assert_eq!(engine.live_gen(), Some(g2), "the old exit did not clear the new slot");

        engine.kill();
        assert_eq!(engine.live_gen(), None);
        assert!(engine.send(g2, "x").is_err());
    }

    #[cfg(unix)]
    #[test]
    fn startup_notes_reach_the_solver_log_once_with_the_first_generation() {
        let engine = ChildProc::new(ENGINE);
        engine.note("WARN could not create the process job: access denied");
        let (emit, ev) = recorder();
        let gen = engine.start_with(sh("exit 0"), emit.clone()).unwrap();
        let (_, logs, _) = ev.until_exit();
        assert_eq!(logs, vec![serde_json::json!({ "gen": gen, "line": "WARN could not create the process job: access denied" })]);
        let _ = engine.start_with(sh("exit 0"), emit).unwrap();
        let (_, logs, _) = ev.until_exit();
        assert!(logs.is_empty(), "a note is delivered once: {logs:?}");
    }

    #[test]
    fn a_failed_spawn_is_an_error_and_leaves_no_engine() {
        let engine = ChildProc::new(ENGINE);
        let (emit, _ev) = recorder();
        let err = engine.start_with(command("/definitely/not/an/engine"), emit).unwrap_err();
        assert!(err.starts_with("Engine could not start: "), "{err}");
        assert_eq!(engine.live_gen(), None);
    }

    /// Counts signals instead of sending them (the seam for "never signal an ended process").
    #[cfg(unix)]
    fn counting() -> (ChildProc, Arc<std::sync::atomic::AtomicUsize>) {
        let n = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let n2 = n.clone();
        (ChildProc::with_signal(ENGINE, Arc::new(move |_pid| { n2.fetch_add(1, Ordering::SeqCst); })), n)
    }

    #[cfg(unix)]
    #[test]
    fn nothing_signals_a_process_that_already_ended() {
        let (engine, signals) = counting();
        let (emit, ev) = recorder();
        let gen = engine.start_with(sh("exit 0"), emit.clone()).unwrap();
        ev.until_exit(); // Terminated received for this generation, the process is reaped
        engine.kill();
        engine.inner.retire(gen);
        assert_eq!(signals.load(Ordering::SeqCst), 0, "kill after the exit");
        // restart over the ended engine
        let gen2 = engine.start_with(sh("exit 0"), emit.clone()).unwrap();
        ev.until_exit();
        let gen3 = engine.start_with(sh("exit 0"), emit).unwrap();
        ev.until_exit();
        assert!(gen3 > gen2);
        assert_eq!(signals.load(Ordering::SeqCst), 0, "restart over ended engines");
        // dropping the engine (app exit) with only ended engines
        drop(engine);
        assert_eq!(signals.load(Ordering::SeqCst), 0, "drop");
    }

    /// The pid an `echo $$; exec sleep 30` test engine reports as its first line.
    #[cfg(unix)]
    fn spawn_sleeper(engine: &ChildProc) -> i32 {
        let (emit, ev) = recorder();
        engine.start_with(sh("echo $$; exec sleep 30"), emit).unwrap();
        let (name, p) = ev.next();
        assert_eq!(name, "engine://line");
        p["line"].as_str().unwrap().parse().unwrap()
    }

    #[cfg(unix)]
    #[test]
    fn a_live_process_is_signalled_exactly_once() {
        let (engine, signals) = counting();
        let mut pids = vec![spawn_sleeper(&engine)];
        engine.kill();
        engine.kill();
        assert_eq!(signals.load(Ordering::SeqCst), 1);
        pids.push(spawn_sleeper(&engine));
        pids.push(spawn_sleeper(&engine)); // replaces: one signal for the first
        assert_eq!(signals.load(Ordering::SeqCst), 2);
        engine.kill(); // app exit: one for the second
        assert_eq!(signals.load(Ordering::SeqCst), 3);
        // the counting signal killed nothing: end exactly the sleepers this test started (never by name: other tests
        // and the developer's own `sleep 30` look the same)
        for pid in pids { unsafe { libc::kill(pid, libc::SIGKILL); } }
    }

    #[cfg(unix)]
    #[test]
    fn killing_never_waits_on_a_write_blocked_by_a_hung_engine() {
        let engine = ChildProc::new(ENGINE);
        let (emit, ev) = recorder();
        // never reads its stdin
        let gen = engine.start_with(sh("echo $$; exec sleep 30"), emit.clone()).unwrap();
        let (name, p) = ev.next();
        assert_eq!(name, "engine://line");
        let pid: i32 = p["line"].as_str().unwrap().parse().unwrap();
        let big = "x".repeat(16 * 1024);
        let t_send = std::time::Instant::now();
        // well past the pipe's capacity and the queue's: the writer blocks, the queue fills, sending still never waits
        let errors: Vec<String> = (0..WRITE_QUEUE + 64).filter_map(|_| engine.send(gen, &big).err()).collect();
        assert!(t_send.elapsed() < Duration::from_secs(2), "sending waited on the hung engine for {:?}", t_send.elapsed());
        // the engine was alive and not reading: a child that died early would answer "engine is not running" instead
        assert!(!errors.is_empty() && errors.iter().all(|e| e == "engine is not reading its input"), "{errors:?}");
        std::thread::sleep(Duration::from_millis(300));
        let t0 = std::time::Instant::now();
        let gen2 = engine.start_with(sh("cat"), emit).unwrap(); // restart
        assert!(t0.elapsed() < Duration::from_secs(2), "restart waited {:?}", t0.elapsed());
        let t1 = std::time::Instant::now();
        while !gone(pid) {
            assert!(t1.elapsed() < Duration::from_secs(2), "the hung engine is still running");
            std::thread::sleep(Duration::from_millis(20));
        }
        engine.send(gen2, "ok").unwrap();
        let t0 = std::time::Instant::now();
        engine.kill(); // window close
        assert!(t0.elapsed() < Duration::from_secs(2));
    }

    #[cfg(unix)]
    #[test]
    fn a_full_queue_is_an_error_not_a_wait() {
        let engine = ChildProc::new(ENGINE);
        let (emit, _ev) = recorder();
        let gen = engine.start_with(sh("exec sleep 30"), emit).unwrap();
        let big = "x".repeat(16 * 1024);
        let t0 = std::time::Instant::now();
        let errors: Vec<String> = (0..WRITE_QUEUE + 64).filter_map(|_| engine.send(gen, &big).err()).collect();
        assert!(t0.elapsed() < Duration::from_secs(2));
        assert!(!errors.is_empty() && errors.iter().all(|e| e == "engine is not reading its input"), "{errors:?}");
        engine.kill();
    }

    #[cfg(unix)]
    #[test]
    fn a_failed_wait_kills_once_and_reports_the_exit_with_its_reason() {
        let (engine, signals) = counting();
        let pid = spawn_sleeper(&engine);
        let gen = engine.live_gen().unwrap();
        let live = engine.inner.slot.lock().unwrap().as_ref().unwrap().live.clone();
        let (emit, ev) = recorder();
        // the plugin could not wait for the process: it sends Error and never Terminated
        let over = handle_event(CommandEvent::Error("wait failed".into()), gen, &live, &engine.inner, &emit);
        assert!(over, "the generation is over");
        let (name, payload) = ev.next();
        assert_eq!(name, "engine://exit");
        assert_eq!(payload["gen"], gen);
        assert_eq!(payload["code"], serde_json::Value::Null);
        assert!(payload["reason"].as_str().unwrap().contains("wait failed"), "{payload}");
        assert_eq!(signals.load(Ordering::SeqCst), 1, "killed once");
        assert_eq!(engine.live_gen(), None, "slot retired");
        engine.kill();
        engine.inner.retire(gen);
        drop(live);
        assert_eq!(signals.load(Ordering::SeqCst), 1, "never signalled again");
        unsafe { libc::kill(pid, libc::SIGKILL); } // the counting signal killed nothing
    }
    #[test]
    fn a_link_named_process_reports_its_spawn_error_and_send_errors_by_name() {
        let link = ChildProc::new(LINK);
        let (emit, _ev) = recorder();
        let err = link.start_with(command("/definitely/not/a/link"), emit).unwrap_err();
        assert!(err.starts_with("KiCad link could not start: "), "{err}");
        assert_eq!(spawn_error(LINK.name, "x"), "KiCad link could not start: x");
        assert_eq!(link.live_gen(), None);
        assert_eq!(link.send(1, "{}"), Err("KiCad link is not running".to_string()));
    }

    /// The link is its own process with its own slot: its crash, its failure to start and its kill leave the engine alone.
    #[cfg(unix)]
    #[test]
    fn a_link_crash_or_failed_start_never_touches_the_engine() {
        let engine = ChildProc::new(ENGINE);
        let link = ChildProc::new(LINK);
        let (emit, ev) = recorder();
        let (lemit, lev) = recorder();
        let g = engine.start_with(sh("cat"), emit).unwrap();
        let lg = link.start_with(sh("exit 7"), lemit.clone()).unwrap();
        let (_, _, exit) = lev.until_exit();
        assert_eq!(exit, serde_json::json!({ "gen": lg, "code": 7 }), "the link's crash is its own exit event");
        assert!(link.start_with(command("/definitely/not/a/link"), lemit.clone()).is_err());
        let lg2 = link.start_with(sh("exec sleep 30"), lemit).unwrap();
        link.kill();
        let (_, _, exit) = lev.until_exit();
        assert_eq!(exit["gen"], lg2);
        assert_eq!(engine.live_gen(), Some(g), "the engine still runs");
        engine.send(g, "still here").unwrap();
        assert_eq!(ev.next(), ("engine://line".to_string(), serde_json::json!({ "gen": g, "line": "still here" })));
        engine.kill();
    }
}
