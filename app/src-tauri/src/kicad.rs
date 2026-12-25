//! The KiCad bridge, shell side: the hand-off from KiCad, the link process and the KiCad plugin install.
//!
//! **Hand-off.** KiCad runs the add-on's launcher (`copperem-kicad`, app/kicad-launcher) with its API socket and token in
//! the environment. The launcher writes them to a private file in the hand-off folder (`handoff_dir_for`: local,
//! non-roaming storage) and starts `CopperEM --kicad-handoff <file>`. The argument reaches this app at start-up (`on_startup`) or, when a window is already
//! open, through the single-instance plugin (`on_second_instance`). `read_handoff` reads the file and deletes it; the
//! token stays in `HandoffState` and goes nowhere but the link process's environment (`EMSOLVER_KICAD_TOKEN`). The webview
//! hears `kicad://handoff {socket}`, or asks `kicad_handoff_take` for a hand-off that arrived before it listened (the one
//! a start by KiCad carries). No command, event or log line carries the token, and `Handoff`'s `Debug` leaves it out.
//! At start-up `sweep_handoffs` deletes hand-off files that were never read (older than 60 s).
//!
//! **Link.** `link_start(channel, socket)` runs `emsolver link` (the engine's sidecar binary) as a second `ChildProc`
//! named `KiCad link`, with the generations, channel, kill and Windows-job semantics of the engine (`proc.rs`) and its own
//! slot, so a link that cannot start, crashes or hangs changes nothing for the engine. The token goes into its
//! environment only when `socket` is the hand-off's socket.
//!
//! **Plugin.** `kicad_plugin_install` writes the add-on folder `dev.copperem.kicad` (plugin.json, icons, the launcher from
//! next to the app's executable and `launch.json`) into the plugins folder of every installed KiCad 10 or later
//! (`plugin_dirs`); `kicad_plugin_remove` deletes those folders and nothing else; `kicad_plugin_status` lists them.

use std::ffi::{OsStr, OsString};
use std::fmt;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::path::BaseDirectory;
use tauri::{AppHandle, Emitter, Manager, Runtime, State};
use tauri_plugin_shell::process::Command;

use crate::package;
use crate::proc::{channel_emit, sidecar_command, ChildProc, LINK};

/// The add-on's folder name and KiCad identifier.
pub const PLUGIN_ID: &str = "dev.copperem.kicad";
/// The launcher's argument naming the hand-off file.
pub const HANDOFF_ARG: &str = "--kicad-handoff";
/// Emitted with `{socket}` when a hand-off was accepted.
pub const HANDOFF_EVENT: &str = "kicad://handoff";
/// The hand-off folder's name, under the runtime dir or the local data dir (the launcher creates it, 0700 on Unix).
pub const HANDOFF_DIR: &str = "kicad-handoff";
/// The link process reads KiCad's token from this variable.
pub const TOKEN_ENV: &str = "EMSOLVER_KICAD_TOKEN";
/// The one socket the token is for: the link sends the token to this socket and to no other.
pub const SOCKET_ENV: &str = "EMSOLVER_KICAD_SOCKET";
/// A hand-off file older than this is refused (the launcher starts the app at once).
pub const MAX_AGE_MS: u128 = 60_000;
/// A hand-off file dated this far ahead of the clock is refused.
pub const MAX_AHEAD_MS: u128 = 5_000;
/// A hand-off file is about 150 bytes; anything this big is not one.
const MAX_HANDOFF_BYTES: u64 = 64 * 1024;
/// The add-on's icons, in `icons/`: 24 and 48 px, for light and for dark toolbars.
pub const ICONS: [&str; 4] = ["light-24.png", "light-48.png", "dark-24.png", "dark-48.png"];
/// Variables that may hold a KiCad token: never inherited by the link process.
const TOKEN_VARS: [&str; 3] = [TOKEN_ENV, SOCKET_ENV, "KICAD_API_TOKEN"];

/// The platforms CopperEM supports (macOS is out of scope).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Os {
    Linux,
    Windows,
}

impl Os {
    pub fn current() -> Os {
        if cfg!(windows) { Os::Windows } else { Os::Linux }
    }

    /// The launcher's file name, which is also the plugin's relative entrypoint.
    pub fn launcher_name(self) -> &'static str {
        match self {
            Os::Linux => "copperem-kicad",
            Os::Windows => "copperem-kicad.exe",
        }
    }

    /// KiCad's folder in the documents folder (KICAD_PATH_STR in KiCad's common/paths.cpp).
    fn kicad_folder(self) -> &'static str {
        match self {
            Os::Linux => "kicad",
            Os::Windows => "KiCad",
        }
    }
}

pub fn now_ms() -> u128 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0)
}

fn nonempty(env: &dyn Fn(&str) -> Option<String>, key: &str) -> Option<String> {
    env(key).filter(|v| !v.is_empty())
}

// ---- hand-off -------------------------------------------------------------------------------------------------------

/// KiCad's connection details from one hand-off. The token is private to this module and the link start.
pub struct Handoff {
    pub socket: String,
    token: String,
}

impl Handoff {
    #[cfg(test)]
    pub(crate) fn new(socket: String, token: String) -> Handoff {
        Handoff { socket, token }
    }

    #[cfg(test)]
    pub(crate) fn token(&self) -> &str {
        &self.token
    }
}

impl fmt::Debug for Handoff {
    /// Never prints the token.
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Handoff").field("socket", &self.socket).field("token", &"<redacted>").finish()
    }
}

/// Managed state: the latest accepted hand-off, and whether the webview has yet to be told of it.
#[derive(Default)]
pub struct HandoffState(pub Mutex<Option<Handoff>>, AtomicBool);

impl HandoffState {
    /// Keeps `h` (replacing an older hand-off) and marks it pending for `take_pending`.
    pub fn set(&self, h: Handoff) {
        if let Ok(mut cur) = self.0.lock() {
            *cur = Some(h);
            self.1.store(true, Ordering::SeqCst);
        }
    }

    #[cfg(test)]
    /// The token for a link to `socket`: the hand-off's, and only when the hand-off was for that socket.
    pub fn token_for(&self, socket: &str) -> Option<String> {
        self.grant_for(socket).map(|(_, token)| token)
    }

    /// `(socket, token)` for a link to `socket`: the hand-off's, and only when the hand-off was for that socket.
    pub fn grant_for(&self, socket: &str) -> Option<(String, String)> {
        let cur = self.0.lock().ok()?;
        cur.as_ref().filter(|h| h.socket == socket).map(|h| (h.socket.clone(), h.token.clone()))
    }

    /// The socket of a hand-off the webview has not taken yet, once.
    pub fn take_pending(&self) -> Option<String> {
        let cur = self.0.lock().ok()?;
        if self.1.swap(false, Ordering::SeqCst) { cur.as_ref().map(|h| h.socket.clone()) } else { None }
    }
}

/// The `kicad://handoff` payload and the `kicad_handoff_take` result: the socket only.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct HandoffEvent {
    pub socket: String,
}

/// The path after `--kicad-handoff`, if any (as the launcher passes it: two arguments).
pub fn parse_handoff_arg(args: &[String]) -> Option<PathBuf> {
    let i = args.iter().position(|a| a == HANDOFF_ARG)?;
    let value = args.get(i + 1)?;
    (!value.is_empty()).then(|| PathBuf::from(value))
}

#[derive(Deserialize)]
struct HandoffFile {
    socket: String,
    token: String,
    written_at_ms: u64,
}

/// Deletes the hand-off file when dropped, so it goes whatever the outcome of reading it.
struct RemoveOnDrop<'a>(&'a Path);

impl Drop for RemoveOnDrop<'_> {
    fn drop(&mut self) {
        match fs::remove_file(self.0) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => eprintln!("CopperEM: could not delete the KiCad hand-off file {}: {e}", self.0.display()),
        }
    }
}

/// `path` must be `<dir>/kicad-*.json`: anything else is neither read nor deleted, so `--kicad-handoff <any file>` can
/// make the app touch nothing outside its own hand-off folder.
fn check_confined(path: &Path, dir: &Path) -> Result<(), String> {
    let outside = || format!("{} is not in the hand-off folder {}", path.display(), dir.display());
    if !path.is_absolute() {
        return Err(outside());
    }
    let name = path.file_name().and_then(OsStr::to_str).ok_or_else(outside)?;
    if !(name.starts_with("kicad-") && name.ends_with(".json")) {
        return Err(format!("{} is not a KiCad hand-off file", path.display()));
    }
    let parent = path.parent().ok_or_else(outside)?;
    match (fs::canonicalize(parent), fs::canonicalize(dir)) {
        (Ok(p), Ok(d)) if p == d => Ok(()),
        _ => Err(outside()),
    }
}

/// The file's bytes: a regular file (a symlink is not followed), on Unix owned by this user with no group or other
/// permission bits.
fn read_private(path: &Path) -> Result<Vec<u8>, String> {
    let shown = path.display();
    let md = fs::symlink_metadata(path).map_err(|e| format!("cannot read {shown}: {e}"))?;
    if !md.file_type().is_file() {
        return Err(format!("{shown} is not a regular file"));
    }
    let mut opts = fs::OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let file = opts.open(path).map_err(|e| format!("cannot read {shown}: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let md = file.metadata().map_err(|e| format!("cannot read {shown}: {e}"))?;
        // SAFETY: geteuid has no arguments and cannot fail.
        let me = unsafe { libc::geteuid() };
        if !md.is_file() || md.uid() != me || md.mode() & 0o077 != 0 {
            return Err(format!("{shown} is not private (it must be yours and readable by you only)"));
        }
    }
    let mut bytes = Vec::new();
    file.take(MAX_HANDOFF_BYTES + 1).read_to_end(&mut bytes).map_err(|e| format!("cannot read {shown}: {e}"))?;
    if bytes.len() as u64 > MAX_HANDOFF_BYTES {
        return Err(format!("{shown} is too big for a KiCad hand-off file"));
    }
    Ok(bytes)
}

/// Reads and deletes a hand-off file written by the launcher in `dir` (the hand-off folder, `handoff_dir_for`).
///
/// Refused: a path that is not `<dir>/kicad-*.json` (not deleted either), a file that is not a regular file, on Unix one
/// that is not the user's own or has any group/other permission bit, malformed JSON or fields, an empty socket, a file
/// written more than 60 s before `now_ms` or more than 5 s after it. Every file inside `dir` is deleted whatever the
/// outcome. Errors name the file, never its contents.
pub fn read_handoff(path: &Path, dir: &Path, now_ms: u128) -> Result<Handoff, String> {
    check_confined(path, dir)?;
    let _remove = RemoveOnDrop(path);
    let bytes = read_private(path)?;
    let shown = path.display();
    // serde's message can quote a value from the file (the token): only its position is kept
    let file: HandoffFile = serde_json::from_slice(&bytes)
        .map_err(|e| format!("{shown} is not a KiCad hand-off file (bad JSON or fields at line {}, column {})", e.line(), e.column()))?;
    if file.socket.is_empty() {
        return Err(format!("{shown} names no KiCad socket"));
    }
    let written = u128::from(file.written_at_ms);
    if written > now_ms + MAX_AHEAD_MS {
        return Err(format!("{shown} is dated in the future (the clock moved?)"));
    }
    if now_ms > written + MAX_AGE_MS {
        return Err(format!("{shown} is older than 60 s"));
    }
    Ok(Handoff { socket: file.socket, token: file.token })
}

/// The hand-off folder: where the launcher writes and the only folder hand-off files are read from. It holds KiCad's
/// token for a moment, so it is on local, per-user storage that does not roam or sit on a network share:
/// - Linux: `$XDG_RUNTIME_DIR/<app id>/kicad-handoff` when that variable is an absolute path (a per-user tmpfs),
///   otherwise `<local data dir>/kicad-handoff`;
/// - Windows: `<local data dir>/kicad-handoff`, i.e. `%LOCALAPPDATA%\<app id>\kicad-handoff` (not Roaming), or the
///   package's `LocalState\kicad-handoff` in the Store version (`private_dir`).
///
/// The launcher decides it the same way (app/kicad-launcher `handoff_dir`) from `launch.json`'s `app_id` and
/// `handoff_dir` (the local data fallback) and its own environment, which it shares with the CopperEM it starts.
pub fn handoff_dir_for(os: Os, env: &dyn Fn(&str) -> Option<String>, app_id: &str, local_data_dir: &Path) -> PathBuf {
    if os == Os::Linux {
        if let Some(runtime) = nonempty(env, "XDG_RUNTIME_DIR").map(PathBuf::from).filter(|p| p.is_absolute()) {
            return runtime.join(app_id).join(HANDOFF_DIR);
        }
    }
    local_data_dir.join(HANDOFF_DIR)
}

/// The app's local data folder; in the Store package its `LocalState` folder (`package.rs`), which the launcher sees too.
fn private_dir<R: Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    match package::family_name() {
        Some(family) => app.path().local_data_dir().map(|d| package::local_state(&d, &family)),
        None => app.path().app_local_data_dir(),
    }
    .map_err(|e| format!("cannot find the local app data folder: {e}"))
}

/// `<private_dir>/kicad-handoff`: `launch.json`'s `handoff_dir`, the folder used when there is no runtime dir.
fn local_handoff_dir<R: Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    private_dir(app).map(|d| d.join(HANDOFF_DIR))
}

/// This app's hand-off folder (`handoff_dir_for` with the real environment).
pub fn handoff_dir<R: Runtime>(app: &AppHandle<R>) -> Result<PathBuf, String> {
    Ok(handoff_dir_for(Os::current(), &env_var, &app.config().identifier, &private_dir(app)?))
}

/// The folders a hand-off is read from: this app's hand-off folder and, when it differs (Linux with a runtime dir), the
/// local data fallback, where a launcher writes whose launch.json has no `app_id` (installed by an older CopperEM) or
/// whose environment has no `XDG_RUNTIME_DIR`. Both are local and private.
fn handoff_dirs<R: Runtime>(app: &AppHandle<R>) -> Result<Vec<PathBuf>, String> {
    let mut dirs = vec![handoff_dir(app)?];
    if let Ok(local) = local_handoff_dir(app) {
        if local != dirs[0] {
            dirs.push(local);
        }
    }
    Ok(dirs)
}

/// The one of `dirs` that holds `path`, which `read_handoff` then confines it to; the first when none does, so that the
/// refusal names the hand-off folder.
pub fn handoff_dir_of<'a>(path: &Path, dirs: &'a [PathBuf]) -> &'a Path {
    dirs.iter().find(|d| check_confined(path, d).is_ok()).unwrap_or(&dirs[0])
}

/// Hand-off files (`kicad-*.json`) older than this are swept at start-up: a valid one is never older than 60 s.
const SWEEP_AGE: std::time::Duration = std::time::Duration::from_secs(60);

/// Deletes the regular files named `kicad-*.json` in `dir` last modified more than 60 s before `now`: hand-offs a
/// launch never read (CopperEM failed to start, or a second start lost its argument). Best effort: a file that cannot be
/// inspected or deleted is left. Nothing is read. Returns the files deleted.
pub fn sweep_handoffs(dir: &Path, now: std::time::SystemTime) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(dir) else { return Vec::new() };
    let mut removed = Vec::new();
    for e in entries.flatten() {
        let name = e.file_name();
        let name = name.to_string_lossy();
        if !(name.starts_with("kicad-") && name.ends_with(".json")) {
            continue;
        }
        let path = e.path();
        let Ok(md) = fs::symlink_metadata(&path) else { continue };
        let old = md.modified().ok().and_then(|m| now.duration_since(m).ok()).is_some_and(|age| age > SWEEP_AGE);
        if (md.is_file() || md.file_type().is_symlink()) && old && fs::remove_file(&path).is_ok() {
            removed.push(path);
        }
    }
    removed.sort();
    removed
}

/// The log line for a sweep: how many files and the folder, never a file's contents. None when nothing was swept.
pub fn sweep_line(dir: &Path, removed: &[PathBuf]) -> Option<String> {
    match removed.len() {
        0 => None,
        n => Some(format!(
            "CopperEM: removed {n} unread KiCad hand-off file{} older than 60 s from {}",
            if n == 1 { "" } else { "s" },
            dir.display()
        )),
    }
}

/// At start-up, before a hand-off on the command line is read: sweeps unread hand-off files from this app's hand-off
/// folder (and from the local data fallback, where an older install's launcher or a session without a runtime dir wrote).
pub fn sweep_at_startup<R: Runtime>(app: &AppHandle<R>) {
    for dir in handoff_dirs(app).unwrap_or_default() {
        if let Some(line) = sweep_line(&dir, &sweep_handoffs(&dir, std::time::SystemTime::now())) {
            eprintln!("{line}");
        }
    }
}

/// Shows, unminimises and focuses the main window.
pub fn show_main_window<R: Runtime>(app: &AppHandle<R>) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Handles `--kicad-handoff <file>` in `args`: reads the file from `dir`; when it is valid, keeps the hand-off and emits
/// `kicad://handoff {socket}`; when not, logs why and keeps the previous hand-off. Returns whether `args` had one.
pub fn on_handoff_args<R: Runtime>(app: &AppHandle<R>, args: &[String], dir: &Path) -> bool {
    let Some(path) = parse_handoff_arg(args) else { return false };
    match read_handoff(&path, dir, now_ms()) {
        Ok(h) => {
            let socket = h.socket.clone();
            match app.try_state::<HandoffState>() {
                Some(state) => state.set(h),
                None => return true,
            }
            eprintln!("CopperEM: KiCad hand-off received for {socket}");
            let _ = app.emit(HANDOFF_EVENT, HandoffEvent { socket });
        }
        Err(e) => eprintln!("CopperEM: KiCad hand-off ignored: {e}"),
    }
    true
}

/// At start-up: a hand-off on the app's own command line (KiCad's button started CopperEM).
pub fn on_startup<R: Runtime>(app: &AppHandle<R>) {
    let args: Vec<String> = std::env::args_os().map(|a| a.to_string_lossy().into_owned()).collect();
    let Some(path) = parse_handoff_arg(&args) else { return };
    show_main_window(app);
    match handoff_dirs(app) {
        Ok(dirs) => { on_handoff_args(app, &args, handoff_dir_of(&path, &dirs)); }
        Err(e) => eprintln!("CopperEM: KiCad hand-off ignored: {e}"),
    }
}

/// The single-instance callback: another start of CopperEM handed its arguments to this one. Its window comes forward,
/// and a hand-off among the arguments is taken over.
pub fn on_second_instance<R: Runtime>(app: &AppHandle<R>, argv: &[String]) {
    show_main_window(app);
    if let Some(path) = parse_handoff_arg(argv) {
        match handoff_dirs(app) {
            Ok(dirs) => { on_handoff_args(app, argv, handoff_dir_of(&path, &dirs)); }
            Err(e) => eprintln!("CopperEM: KiCad hand-off ignored: {e}"),
        }
    }
}

/// Whether the single-instance plugin can work: on Linux it needs a D-Bus session bus that answers. Without one the app
/// runs without the plugin (each start is its own window) and says so in one line.
pub fn single_instance_supported() -> bool {
    #[cfg(target_os = "linux")]
    {
        // SAFETY: geteuid has no arguments and cannot fail.
        let uid = unsafe { libc::geteuid() };
        session_bus_available(&|k| std::env::var(k).ok(), uid, &bus_reachable)
    }
    #[cfg(not(target_os = "linux"))]
    {
        true
    }
}

/// A unix socket a D-Bus session bus may listen on.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
#[derive(Clone, Debug, PartialEq)]
pub enum BusSocket {
    Path(PathBuf),
    Abstract(Vec<u8>),
}

/// A D-Bus address value with its `%XX` escapes decoded.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
fn dbus_unescape(v: &str) -> Vec<u8> {
    let b = v.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    let hex = |c: u8| (c as char).to_digit(16);
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let (Some(h), Some(l)) = (hex(b[i + 1]), hex(b[i + 2])) {
                out.push((h * 16 + l) as u8);
                i += 3;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    out
}

/// Where the session bus is, as zbus (the plugin's D-Bus library) finds it: the unix sockets of
/// `DBUS_SESSION_BUS_ADDRESS` (`path=` or `abstract=`, every `;`-separated entry), else `$XDG_RUNTIME_DIR/bus`, else
/// `/run/user/<uid>/bus`. `None` when the address has an entry this cannot judge (another transport): the plugin tries.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
pub fn session_bus_sockets(env: &dyn Fn(&str) -> Option<String>, uid: u32) -> Option<Vec<BusSocket>> {
    let Some(address) = nonempty(env, "DBUS_SESSION_BUS_ADDRESS") else {
        let runtime = nonempty(env, "XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or_else(|| PathBuf::from(format!("/run/user/{uid}")));
        return Some(vec![BusSocket::Path(runtime.join("bus"))]);
    };
    let mut sockets = Vec::new();
    for entry in address.split(';').filter(|e| !e.is_empty()) {
        let (transport, params) = entry.split_once(':')?;
        if transport != "unix" {
            return None;
        }
        let socket = params.split(',').find_map(|kv| match kv.split_once('=') {
            Some(("path", v)) => Some(BusSocket::Path(PathBuf::from(String::from_utf8_lossy(&dbus_unescape(v)).into_owned()))),
            Some(("abstract", v)) => Some(BusSocket::Abstract(dbus_unescape(v))),
            _ => None,
        })?;
        sockets.push(socket);
    }
    Some(sockets)
}

/// A session bus that answers: one of `session_bus_sockets` accepts a connection (`reachable`), or the address is of a
/// kind this cannot judge. (tauri-plugin-single-instance 2.5.5 also launches normally when it cannot connect, but says so
/// only through `tracing`, which this app does not print.)
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
pub fn session_bus_available(env: &dyn Fn(&str) -> Option<String>, uid: u32, reachable: &dyn Fn(&BusSocket) -> bool) -> bool {
    match session_bus_sockets(env, uid) {
        None => true,
        Some(sockets) => sockets.iter().any(reachable),
    }
}

/// Whether a unix socket accepts a connection (closed again at once; a D-Bus daemon just sees a client leave).
#[cfg(target_os = "linux")]
pub fn bus_reachable(socket: &BusSocket) -> bool {
    use std::os::linux::net::SocketAddrExt;
    use std::os::unix::net::{SocketAddr, UnixStream};
    match socket {
        BusSocket::Path(p) => UnixStream::connect(p).is_ok(),
        BusSocket::Abstract(name) => SocketAddr::from_abstract_name(name).and_then(|a| UnixStream::connect_addr(&a)).is_ok(),
    }
}

#[tauri::command]
pub fn kicad_handoff_take(state: State<'_, HandoffState>) -> Option<HandoffEvent> {
    state.take_pending().map(|socket| HandoffEvent { socket })
}

// ---- link process ---------------------------------------------------------------------------------------------------

/// Managed state: the link process.
#[derive(Clone)]
pub struct Link(pub ChildProc);

impl Default for Link {
    fn default() -> Self {
        Link(ChildProc::new(LINK))
    }
}

/// The link's environment: `vars` (the app's own) without any variable that may hold a KiCad token, plus
/// `EMSOLVER_KICAD_TOKEN` and, next to it, `EMSOLVER_KICAD_SOCKET` (the one socket the link may send it to) when
/// `grant` = `(socket, token)` is given. (Names compare case-insensitively, as on Windows.)
pub fn link_env<I: IntoIterator<Item = (OsString, OsString)>>(vars: I, grant: Option<(&str, &str)>) -> Vec<(OsString, OsString)> {
    let secret = |k: &OsString| TOKEN_VARS.iter().any(|s| k.to_string_lossy().eq_ignore_ascii_case(s));
    let mut v: Vec<(OsString, OsString)> = vars.into_iter().filter(|(k, _)| !secret(k)).collect();
    if let Some((socket, token)) = grant {
        v.push((TOKEN_ENV.into(), token.into()));
        v.push((SOCKET_ENV.into(), socket.into()));
    }
    v
}

/// `cmd` with the link's environment (`link_env` of the app's environment): the token travels there, never in argv.
pub fn with_link_env(cmd: Command, grant: Option<(&str, &str)>) -> Command {
    cmd.env_clear().envs(link_env(std::env::vars_os(), grant))
}

/// Starts (or replaces) the link process, `emsolver link`, and returns its generation. Its output, crash or exit goes
/// through `channel` like the engine's; a failure to start is an error `KiCad link could not start: <reason>`.
#[tauri::command]
pub async fn link_start(
    app: AppHandle,
    link: State<'_, Link>,
    handoff: State<'_, HandoffState>,
    channel: Channel<InvokeResponseBody>,
    socket: String,
) -> Result<u64, String> {
    let grant = handoff.grant_for(&socket);
    let command = with_link_env(sidecar_command(&app, LINK, "link")?, grant.as_ref().map(|(s, t)| (s.as_str(), t.as_str())));
    link.0.start_with(command, channel_emit(channel))
}

#[tauri::command]
pub fn link_send(link: State<'_, Link>, gen: u64, line: String) -> Result<(), String> {
    link.0.send(gen, &line)
}

/// Kills the link process (async: on Windows the kill waits for taskkill, which must not hold the main thread).
#[tauri::command]
pub async fn link_stop(link: State<'_, Link>) -> Result<(), String> {
    link.0.kill();
    Ok(())
}

// ---- plugin folders -------------------------------------------------------------------------------------------------

/// KiCad's per-user folder, the parent of its `<major>.<minor>` folders (KiCad's PATHS::getUserDocumentPath):
/// `KICAD_DOCUMENTS_HOME` (an absolute path) replaces the documents folder, which is `$XDG_DATA_HOME` or
/// `<home>/.local/share` on Linux and the known Documents folder (which may be redirected, to OneDrive for example) on
/// Windows; KiCad appends `kicad` (Linux) or `KiCad` (Windows).
fn kicad_base(env: &dyn Fn(&str) -> Option<String>, home: &Path, documents: Option<&Path>, os: Os) -> PathBuf {
    let absolute = |key: &str| nonempty(env, key).map(PathBuf::from).filter(|p| p.is_absolute());
    let docs = absolute("KICAD_DOCUMENTS_HOME").unwrap_or_else(|| match os {
        Os::Linux => absolute("XDG_DATA_HOME").unwrap_or_else(|| home.join(".local").join("share")),
        Os::Windows => documents.map(Path::to_path_buf).unwrap_or_else(|| home.join("Documents")),
    });
    docs.join(os.kicad_folder())
}

/// The `<major>.0` folders in `base` with major 10 or later, in version order.
fn installed_versions(base: &Path) -> Vec<String> {
    let Ok(entries) = fs::read_dir(base) else { return Vec::new() };
    let mut found: Vec<(u32, String)> = entries
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().to_str()?.to_string();
            let major = name.strip_suffix(".0")?;
            if major.is_empty() || major.starts_with('0') || !major.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            let major: u32 = major.parse().ok()?;
            (major >= 10 && e.path().is_dir()).then_some((major, name))
        })
        .collect();
    found.sort();
    found.into_iter().map(|(_, name)| name).collect()
}

/// Where the add-on goes: `<base>/<major>.0/plugins/dev.copperem.kicad` for every installed KiCad 10 or later, else
/// KiCad 10's (`<base>/10.0/plugins/dev.copperem.kicad`). `base` as `kicad_base`.
pub fn plugin_dirs(env: &dyn Fn(&str) -> Option<String>, home: &Path, documents: Option<&Path>, os: Os) -> Vec<PathBuf> {
    let base = kicad_base(env, home, documents, os);
    let mut versions = installed_versions(&base);
    if versions.is_empty() {
        versions.push("10.0".to_string());
    }
    versions.into_iter().map(|v| base.join(v).join("plugins").join(PLUGIN_ID)).collect()
}

/// The add-on's plugin.json for `os`: app/kicad-plugin/plugin.json on Linux; on Windows the entrypoint is the launcher's
/// `.exe`. KiCad needs a relative entrypoint (it resolves it in the add-on folder, which is also its working directory).
pub fn plugin_json(os: Os) -> String {
    format!(
        r#"{{
  "$schema": "https://go.kicad.org/api/schemas/v1",
  "identifier": "{PLUGIN_ID}",
  "name": "CopperEM",
  "description": "Open the board in CopperEM and link the two (cross-probe, solve live board).",
  "runtime": {{
    "type": "exec"
  }},
  "actions": [
    {{
      "identifier": "open",
      "name": "Open in CopperEM",
      "description": "Open this board in CopperEM and link the two",
      "show-button": true,
      "scopes": ["pcb"],
      "entrypoint": "{entrypoint}",
      "icons-light": ["icons/light-24.png", "icons/light-48.png"],
      "icons-dark": ["icons/dark-24.png", "icons/dark-48.png"]
    }}
  ]
}}
"#,
        entrypoint = os.launcher_name()
    )
}

/// The launcher's `launch.json`: which CopperEM to start and where to write the hand-off: `handoff_dir` is the local
/// data fallback, and `app_id` lets the launcher pick `$XDG_RUNTIME_DIR/<app_id>/kicad-handoff` as `handoff_dir_for` does.
pub fn launch_json(app: &Path, handoff_dir: &Path, app_id: &str) -> Result<String, String> {
    let utf8 = |p: &Path| p.to_str().map(str::to_string).ok_or_else(|| format!("{} is not a UTF-8 path", p.display()));
    let doc = serde_json::json!({ "app": utf8(app)?, "handoff_dir": utf8(handoff_dir)?, "app_id": app_id });
    serde_json::to_string_pretty(&doc).map(|s| s + "\n").map_err(|e| e.to_string())
}

/// The CopperEM the launcher starts: the AppImage file when running from one (`current_exe` is then inside a temporary
/// mount that is gone after exit), else this executable. `APPIMAGE` is trusted only when `current_exe` is under
/// `$APPDIR` or under a `.mount_*` folder of `temp_dir` (as tauri-utils checks): the variable is inherited by
/// children, so a CopperEM started from another AppImage must not take that one's path.
pub fn app_path(env: &dyn Fn(&str) -> Option<String>, current_exe: &Path, temp_dir: &Path) -> PathBuf {
    let under_appdir = nonempty(env, "APPDIR")
        .map(PathBuf::from)
        .is_some_and(|d| d.parent().is_some() && current_exe.starts_with(&d));
    let in_mount = current_exe
        .strip_prefix(temp_dir)
        .ok()
        .and_then(|rel| rel.components().next())
        .is_some_and(|c| c.as_os_str().to_string_lossy().starts_with(".mount_"));
    match nonempty(env, "APPIMAGE") {
        Some(image) if under_appdir || in_mount => PathBuf::from(image),
        _ => current_exe.to_path_buf(),
    }
}

/// What an install copies or writes.
pub struct PluginSource {
    /// The shipped icons (the `kicad-plugin/icons` resource).
    pub icons_dir: PathBuf,
    /// The launcher next to the app's executable.
    pub launcher: PathBuf,
    /// `launch.json`'s `app`.
    pub app: PathBuf,
    /// `launch.json`'s `handoff_dir`: the local data fallback (`<app local data dir>/kicad-handoff`).
    pub handoff_dir: PathBuf,
    /// `launch.json`'s `app_id`: the app's identifier.
    pub app_id: String,
}

/// Removes a file, a symlink (not its target) or a folder tree; a missing path is fine.
fn remove_tree(p: &Path) -> std::io::Result<()> {
    match fs::symlink_metadata(p) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
        Ok(md) if md.file_type().is_symlink() => fs::remove_file(p).or_else(|_| fs::remove_dir(p)),
        Ok(md) if md.is_dir() => fs::remove_dir_all(p),
        Ok(_) => fs::remove_file(p),
    }
}

/// Prefix of the folders an install stages or parks in `<ver>/`, beside `plugins/`: KiCad does not scan there, and the
/// name never carries the add-on's identifier.
const STAGE_PREFIX: &str = ".copperem-plugin-";

/// The stage (`kind` "new") or parked old folder (`kind` "old") of an install at `target`: in the parent of `plugins/`.
fn staging(target: &Path, kind: &str, tag: &str) -> PathBuf {
    let plugins = target.parent().unwrap_or(target);
    plugins.parent().unwrap_or(plugins).join(format!("{STAGE_PREFIX}{kind}-{tag}"))
}

/// Removes what an interrupted install left, best effort and logged: `<ver>/.copperem-plugin-*` and the
/// `plugins/.dev.copperem.kicad.new-*` / `.old-*` folders earlier versions staged inside `plugins/` (KiCad scans
/// hidden folders there). Nothing else is touched.
fn sweep(target: &Path) {
    let Some(plugins) = target.parent() else { return };
    let legacy = [format!(".{PLUGIN_ID}.new-"), format!(".{PLUGIN_ID}.old-")];
    let mut dirs = vec![(plugins.to_path_buf(), Vec::from(legacy))];
    if let Some(ver) = plugins.parent() {
        dirs.push((ver.to_path_buf(), vec![STAGE_PREFIX.to_string()]));
    }
    for (dir, prefixes) in dirs {
        let Ok(rd) = fs::read_dir(&dir) else { continue };
        for entry in rd.flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if prefixes.iter().any(|p| name.starts_with(p.as_str())) {
                match remove_tree(&entry.path()) {
                    Ok(()) => eprintln!("CopperEM: removed a leftover KiCad plugin folder {}", entry.path().display()),
                    Err(e) => eprintln!("CopperEM: could not remove the leftover {}: {e}", entry.path().display()),
                }
            }
        }
    }
}

/// Writes a complete add-on folder at `stage` (which must not exist); plugin.json comes last.
fn write_folder(stage: &Path, src: &PluginSource, os: Os, launch: &str) -> Result<(), String> {
    let err = |p: &Path, e: std::io::Error| format!("cannot write {}: {e}", p.display());
    fs::create_dir(stage).map_err(|e| err(stage, e))?;
    let icons = stage.join("icons");
    fs::create_dir(&icons).map_err(|e| err(&icons, e))?;
    for icon in ICONS {
        fs::copy(src.icons_dir.join(icon), icons.join(icon)).map_err(|e| err(&icons.join(icon), e))?;
    }
    let launcher = stage.join(os.launcher_name());
    fs::copy(&src.launcher, &launcher).map_err(|e| err(&launcher, e))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&launcher, fs::Permissions::from_mode(0o755)).map_err(|e| err(&launcher, e))?;
    }
    let launch_path = stage.join("launch.json");
    fs::write(&launch_path, launch).map_err(|e| err(&launch_path, e))?;
    let plugin = stage.join("plugin.json");
    fs::write(&plugin, plugin_json(os)).map_err(|e| err(&plugin, e))
}

/// Installs at one target: the folder is staged beside `plugins/` and renamed into place, so KiCad never sees half an add-on,
/// and an older install is replaced only once the new folder is complete (and put back if the swap fails).
fn install_one(target: &Path, src: &PluginSource, os: Os, launch: &str) -> Result<(), String> {
    if target.file_name() != Some(OsStr::new(PLUGIN_ID)) {
        return Err(format!("{} is not a {PLUGIN_ID} folder", target.display()));
    }
    let plugins = target.parent().ok_or_else(|| format!("{} has no parent folder", target.display()))?;
    fs::create_dir_all(plugins).map_err(|e| format!("cannot create {}: {e}", plugins.display()))?;
    static N: AtomicU64 = AtomicU64::new(0);
    let tag = format!("{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst));
    sweep(target);
    let stage = staging(target, "new", &tag);
    let old = staging(target, "old", &tag);
    let _ = remove_tree(&stage);
    if let Err(e) = write_folder(&stage, src, os, launch) {
        let _ = remove_tree(&stage);
        return Err(e);
    }
    let had_old = fs::symlink_metadata(target).is_ok();
    if had_old {
        let _ = remove_tree(&old);
        if let Err(e) = fs::rename(target, &old) {
            let _ = remove_tree(&stage);
            return Err(format!("cannot replace the older plugin in {} (close KiCad and try again): {e}", target.display()));
        }
    }
    if let Err(e) = fs::rename(&stage, target) {
        if had_old {
            let _ = fs::rename(&old, target);
        }
        let _ = remove_tree(&stage);
        return Err(format!("cannot move the plugin into {}: {e}", target.display()));
    }
    if had_old {
        let _ = remove_tree(&old);
    }
    Ok(())
}

fn shown(paths: &[PathBuf]) -> String {
    paths.iter().map(|p| p.display().to_string()).collect::<Vec<_>>().join(", ")
}

/// Installs the add-on at every target, replacing older installs. The launcher and icons are checked first: when one is
/// missing nothing is written. Returns the targets installed; an error names every target that failed (and those done).
pub fn install(targets: &[PathBuf], src: &PluginSource, os: Os) -> Result<Vec<PathBuf>, String> {
    if !src.launcher.is_file() {
        return Err(format!(
            "The KiCad launcher {} is missing next to CopperEM, so the KiCad plugin was not installed. Reinstall CopperEM.",
            src.launcher.display()
        ));
    }
    for icon in ICONS {
        let p = src.icons_dir.join(icon);
        if !p.is_file() {
            return Err(format!("The KiCad plugin icon {} is missing, so the plugin was not installed. Reinstall CopperEM.", p.display()));
        }
    }
    let launch = launch_json(&src.app, &src.handoff_dir, &src.app_id)?;
    let (mut done, mut failed) = (Vec::new(), Vec::new());
    for t in targets {
        match install_one(t, src, os, &launch) {
            Ok(()) => done.push(t.clone()),
            Err(e) => failed.push(e),
        }
    }
    if failed.is_empty() {
        return Ok(done);
    }
    let mut msg = format!("Could not install the KiCad plugin: {}", failed.join("; "));
    if !done.is_empty() {
        msg += &format!(" (installed in {})", shown(&done));
    }
    Err(msg)
}

/// The targets that hold an installed add-on.
pub fn installed(targets: &[PathBuf]) -> Vec<PathBuf> {
    targets.iter().filter(|t| t.join("plugin.json").is_file()).cloned().collect()
}

/// Deletes the add-on at every target: only a folder (or a symlink to one, not its contents) named exactly
/// `dev.copperem.kicad`, nothing else. Returns the folders removed.
pub fn remove(targets: &[PathBuf]) -> Result<Vec<PathBuf>, String> {
    let (mut removed, mut failed) = (Vec::new(), Vec::new());
    for t in targets {
        if t.file_name() != Some(OsStr::new(PLUGIN_ID)) {
            continue;
        }
        sweep(t);
        let Ok(md) = fs::symlink_metadata(t) else { continue };
        if !(md.is_dir() || md.file_type().is_symlink()) {
            continue;
        }
        match remove_tree(t) {
            Ok(()) => removed.push(t.clone()),
            Err(e) => failed.push(format!("{}: {e}", t.display())),
        }
    }
    if failed.is_empty() {
        Ok(removed)
    } else {
        Err(format!("Could not remove the KiCad plugin from {}", failed.join("; ")))
    }
}

#[derive(Serialize)]
pub struct PluginStatus {
    pub installed: Vec<String>,
    pub targets: Vec<String>,
}

#[derive(Serialize)]
pub struct PluginInstalled {
    pub installed: Vec<String>,
}

#[derive(Serialize)]
pub struct PluginRemoved {
    pub removed: Vec<String>,
}

fn strings(paths: &[PathBuf]) -> Vec<String> {
    paths.iter().map(|p| p.display().to_string()).collect()
}

fn env_var(key: &str) -> Option<String> {
    std::env::var(key).ok()
}

/// Install and remove run one at a time (two clicks, or an install racing a remove, never interleave in a folder).
static PLUGIN_LOCK: Mutex<()> = Mutex::new(());

/// The plugin folders on this machine (`plugin_dirs` with the real environment, home and known Documents folder).
fn targets(app: &AppHandle) -> Result<Vec<PathBuf>, String> {
    let home = app.path().home_dir().map_err(|e| format!("cannot find your home folder: {e}"))?;
    let documents = app.path().document_dir().ok();
    Ok(plugin_dirs(&env_var, &home, documents.as_deref(), Os::current()))
}

#[tauri::command]
pub async fn kicad_plugin_status(app: AppHandle) -> Result<PluginStatus, String> {
    let t = targets(&app)?;
    Ok(PluginStatus { installed: strings(&installed(&t)), targets: strings(&t) })
}

/// What the launcher starts: `app_path`, or the execution alias of the Store package.
fn installed_app(app: &AppHandle, exe: &Path) -> Result<PathBuf, String> {
    let Some(family) = package::family_name() else { return Ok(app_path(&env_var, exe, &std::env::temp_dir())) };
    let local = app.path().local_data_dir().map_err(|e| format!("cannot find the local app data folder: {e}"))?;
    let alias = package::alias_path(&local, &family);
    // the alias is a reparse point that cannot be opened as a file, so ask for the entry itself
    if fs::symlink_metadata(&alias).is_err() {
        return Err("Windows has CopperEM's app execution alias turned off, and the KiCad plugin needs it. Turn on copperem.exe \
                    in Settings > Apps > Advanced app settings > App execution aliases, then install the plugin again."
            .into());
    }
    Ok(alias)
}

#[tauri::command]
pub async fn kicad_plugin_install(app: AppHandle) -> Result<PluginInstalled, String> {
    let os = Os::current();
    let exe = std::env::current_exe().map_err(|e| format!("cannot find CopperEM's own path: {e}"))?;
    let launcher = exe.parent().ok_or("cannot find CopperEM's folder")?.join(os.launcher_name());
    let icons_dir = app
        .path()
        .resolve("kicad-plugin/icons", BaseDirectory::Resource)
        .map_err(|e| format!("cannot find the KiCad plugin's icons: {e}"))?;
    let src = PluginSource {
        icons_dir,
        launcher,
        app: installed_app(&app, &exe)?,
        handoff_dir: local_handoff_dir(&app)?,
        app_id: app.config().identifier.clone(),
    };
    let _one_at_a_time = PLUGIN_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let done = install(&targets(&app)?, &src, os)?;
    Ok(PluginInstalled { installed: strings(&done) })
}

#[tauri::command]
pub async fn kicad_plugin_remove(app: AppHandle) -> Result<PluginRemoved, String> {
    let _one_at_a_time = PLUGIN_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let removed = remove(&targets(&app)?)?;
    Ok(PluginRemoved { removed: strings(&removed) })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::Duration;

    const TOKEN: &str = "tok-5f1d7c2e-9a41-4b7e-8c33-0d2f6b1a9e77";
    const SOCKET: &str = "ipc:///tmp/kicad/api.sock";

    /// A fresh folder under the system temp dir, removed when dropped.
    struct TempDir(PathBuf);
    impl TempDir {
        fn new(tag: &str) -> TempDir {
            static N: AtomicUsize = AtomicUsize::new(0);
            let n = N.fetch_add(1, Ordering::SeqCst);
            let p = std::env::temp_dir().join(format!("copperem-kicad-test-{}-{tag}-{n}", std::process::id()));
            let _ = fs::remove_dir_all(&p);
            fs::create_dir_all(&p).unwrap();
            TempDir(p)
        }
        fn path(&self) -> &Path { &self.0 }
    }
    impl Drop for TempDir {
        fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
    }

    fn now() -> u128 { now_ms() }

    /// A private hand-off folder (0700 on Unix, as the launcher makes it) inside a temp folder.
    fn handoff_folder(t: &TempDir) -> PathBuf {
        let dir = t.path().join("app data").join(HANDOFF_DIR);
        fs::create_dir_all(&dir).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
        }
        dir
    }

    /// Writes a hand-off file the way the launcher does (owner-only on Unix).
    fn write_file(dir: &Path, name: &str, text: &str) -> PathBuf {
        let p = dir.join(name);
        fs::write(&p, text).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&p, fs::Permissions::from_mode(0o600)).unwrap();
        }
        p
    }

    fn handoff_text(socket: &str, token: &str, written_at_ms: u128) -> String {
        serde_json::json!({ "socket": socket, "token": token, "written_at_ms": written_at_ms as u64 }).to_string()
    }

    fn env_of(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let map: Vec<(String, String)> = pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        move |k: &str| map.iter().find(|(name, _)| name == k).map(|(_, v)| v.clone())
    }

    // ---- hand-off ----------------------------------------------------------------------------------------------------

    #[test]
    fn parse_handoff_arg_finds_path() {
        let args = |a: &[&str]| a.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            parse_handoff_arg(&args(&["/opt/CopperEM/copperem", "--kicad-handoff", "/h/kicad-1-2.json"])),
            Some(PathBuf::from("/h/kicad-1-2.json"))
        );
        // as the single-instance plugin forwards it: the executable first, a path with spaces
        assert_eq!(
            parse_handoff_arg(&args(&["copperem", "--verbose", "--kicad-handoff", "C:\\Users\\Zoë M\\kicad-1-2.json"])),
            Some(PathBuf::from("C:\\Users\\Zoë M\\kicad-1-2.json"))
        );
        assert_eq!(parse_handoff_arg(&args(&["copperem"])), None);
        assert_eq!(parse_handoff_arg(&args(&["copperem", "--kicad-handoff"])), None, "no value");
        assert_eq!(parse_handoff_arg(&args(&["copperem", "--kicad-handoff", ""])), None, "empty value");
        assert_eq!(parse_handoff_arg(&args(&["copperem", "/h/kicad-1-2.json"])), None, "a bare path is not a hand-off");
    }

    #[test]
    fn read_handoff_accepts_a_fresh_private_file() {
        let t = TempDir::new("fresh");
        let dir = handoff_folder(&t);
        let now = now();
        let p = write_file(&dir, "kicad-10-20.json", &handoff_text(SOCKET, TOKEN, now - 1_000));
        let h = read_handoff(&p, &dir, now).unwrap();
        assert_eq!(h.socket, SOCKET);
        assert_eq!(h.token(), TOKEN);
        // a Windows named pipe socket and JSON escapes come through as written
        let p = write_file(&dir, "kicad-10-21.json", &handoff_text("ipc://\\\\.\\pipe\\kicad \"api\"", "t\"k", now));
        let h = read_handoff(&p, &dir, now).unwrap();
        assert_eq!(h.socket, "ipc://\\\\.\\pipe\\kicad \"api\"");
        assert_eq!(h.token(), "t\"k");
    }

    #[test]
    fn read_handoff_rejects_old_files() {
        let t = TempDir::new("old");
        let dir = handoff_folder(&t);
        let now = now();
        let p = write_file(&dir, "kicad-1-1.json", &handoff_text(SOCKET, TOKEN, now - 61_000));
        let e = read_handoff(&p, &dir, now).unwrap_err();
        assert!(e.contains("older than 60 s"), "{e}");
        assert!(!e.contains(TOKEN), "{e}");
        // 60 s exactly is still accepted
        let p = write_file(&dir, "kicad-1-2.json", &handoff_text(SOCKET, TOKEN, now - 60_000));
        assert!(read_handoff(&p, &dir, now).is_ok());
    }

    #[test]
    fn read_handoff_rejects_files_from_the_future() {
        let t = TempDir::new("future");
        let dir = handoff_folder(&t);
        let now = now();
        let p = write_file(&dir, "kicad-1-1.json", &handoff_text(SOCKET, TOKEN, now + 5_001));
        let e = read_handoff(&p, &dir, now).unwrap_err();
        assert!(e.contains("in the future"), "{e}");
        assert!(!p.exists());
        // a clock 5 s ahead is tolerated
        let p = write_file(&dir, "kicad-1-2.json", &handoff_text(SOCKET, TOKEN, now + 5_000));
        assert!(read_handoff(&p, &dir, now).is_ok());
    }

    #[test]
    fn read_handoff_rejects_malformed_json_without_echoing_it() {
        let t = TempDir::new("malformed");
        let dir = handoff_folder(&t);
        let now = now();
        for (i, text) in [
            "{".to_string(),
            "[]".to_string(),
            format!("{{\"socket\":\"{SOCKET}\",\"written_at_ms\":{now}}}"), // no token
            format!("{{\"socket\":\"{SOCKET}\",\"token\":\"{TOKEN}\",\"written_at_ms\":\"{TOKEN}\"}}"),
            format!("{{\"socket\":7,\"token\":\"{TOKEN}\",\"written_at_ms\":{now}}}"),
            format!("{{\"socket\":\"\",\"token\":\"{TOKEN}\",\"written_at_ms\":{now}}}"), // empty socket
        ]
        .iter()
        .enumerate()
        {
            let p = write_file(&dir, &format!("kicad-2-{i}.json"), text);
            let e = read_handoff(&p, &dir, now).unwrap_err();
            assert!(!e.contains(TOKEN), "the error echoes the file: {e}");
            assert!(!p.exists(), "a rejected file is deleted: {text}");
        }
    }

    #[test]
    fn read_handoff_deletes_the_file() {
        let t = TempDir::new("delete");
        let dir = handoff_folder(&t);
        let now = now();
        let ok = write_file(&dir, "kicad-3-1.json", &handoff_text(SOCKET, TOKEN, now));
        read_handoff(&ok, &dir, now).unwrap();
        assert!(!ok.exists(), "deleted after a successful read");
        let old = write_file(&dir, "kicad-3-2.json", &handoff_text(SOCKET, TOKEN, now - 120_000));
        read_handoff(&old, &dir, now).unwrap_err();
        assert!(!old.exists(), "deleted after a rejection");
        // a second read of the same path fails cleanly
        assert!(read_handoff(&ok, &dir, now).is_err());
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
    }

    #[cfg(unix)]
    #[test]
    fn read_handoff_rejects_group_readable() {
        use std::os::unix::fs::PermissionsExt;
        let t = TempDir::new("perm");
        let dir = handoff_folder(&t);
        let now = now();
        for (i, mode) in [0o640, 0o604, 0o620, 0o602].into_iter().enumerate() {
            let p = write_file(&dir, &format!("kicad-4-{i}.json"), &handoff_text(SOCKET, TOKEN, now));
            fs::set_permissions(&p, fs::Permissions::from_mode(mode)).unwrap();
            let e = read_handoff(&p, &dir, now).unwrap_err();
            assert!(e.contains("not private"), "{mode:o}: {e}");
            assert!(!p.exists(), "{mode:o}: deleted");
        }
    }

    #[cfg(unix)]
    #[test]
    fn read_handoff_rejects_a_file_of_another_user_and_symlinks() {
        let t = TempDir::new("owner");
        let dir = handoff_folder(&t);
        let now = now();
        // only root can give a file away: the ownership check runs as root here and is skipped for other users
        if unsafe { libc::geteuid() } == 0 {
            let p = write_file(&dir, "kicad-5-1.json", &handoff_text(SOCKET, TOKEN, now));
            std::os::unix::fs::chown(&p, Some(65534), None).unwrap();
            let e = read_handoff(&p, &dir, now).unwrap_err();
            assert!(e.contains("not private"), "{e}");
            assert!(!p.exists());
        }
        // a symlink in the folder is not followed (its target is left alone), and the link is removed
        let target = write_file(t.path(), "elsewhere.json", &handoff_text(SOCKET, TOKEN, now));
        let link = dir.join("kicad-5-2.json");
        std::os::unix::fs::symlink(&target, &link).unwrap();
        let e = read_handoff(&link, &dir, now).unwrap_err();
        assert!(e.contains("not a regular file"), "{e}");
        assert!(fs::symlink_metadata(&link).is_err(), "the link is removed");
        assert!(target.exists(), "its target is untouched");
    }

    #[test]
    fn read_handoff_only_reads_inside_the_handoff_folder() {
        let t = TempDir::new("confined");
        let dir = handoff_folder(&t);
        let now = now();
        // a valid-looking file outside the folder is neither read nor deleted
        let outside = write_file(t.path(), "kicad-6-1.json", &handoff_text(SOCKET, TOKEN, now));
        let e = read_handoff(&outside, &dir, now).unwrap_err();
        assert!(e.contains("not in the hand-off folder"), "{e}");
        assert!(outside.exists(), "a file outside the folder is never deleted");
        // the same through `..`
        let dotdot = dir.join("..").join("..").join("kicad-6-1.json");
        assert!(read_handoff(&dotdot, &dir, now).is_err());
        assert!(outside.exists());
        // `--kicad-handoff /etc/passwd` cannot make the app delete (or read) an arbitrary file
        #[cfg(unix)]
        {
            let e = read_handoff(Path::new("/etc/passwd"), &dir, now).unwrap_err();
            assert!(!e.is_empty());
            assert!(Path::new("/etc/passwd").exists());
        }
        // a relative path, and a name the launcher never writes, inside the folder: rejected, left alone
        assert!(read_handoff(Path::new("kicad-6-2.json"), &dir, now).is_err());
        let odd = write_file(&dir, "notes.txt", "keep me");
        assert!(read_handoff(&odd, &dir, now).is_err());
        assert!(odd.exists());
        // no hand-off folder at all: nothing is read
        let missing = t.path().join("missing").join(HANDOFF_DIR);
        assert!(read_handoff(&missing.join("kicad-6-3.json"), &missing, now).is_err());
    }

    #[test]
    fn handoff_debug_never_prints_the_token() {
        let t = TempDir::new("debug");
        let dir = handoff_folder(&t);
        let p = write_file(&dir, "kicad-7-1.json", &handoff_text(SOCKET, TOKEN, now()));
        let h = read_handoff(&p, &dir, now()).unwrap();
        let printed = format!("{h:?}");
        assert!(!printed.contains(TOKEN), "{printed}");
        assert!(printed.contains(SOCKET), "{printed}");
        let state = HandoffState::default();
        state.set(h);
        assert!(!format!("{:?}", state.0.lock().unwrap()).contains(TOKEN));
        assert!(!format!("{:#?}", state.0.lock().unwrap()).contains(TOKEN));
    }

    #[test]
    fn the_token_goes_only_to_a_link_for_the_handoff_socket() {
        let state = HandoffState::default();
        assert_eq!(state.token_for(SOCKET), None, "no hand-off yet");
        state.set(Handoff::new(SOCKET.into(), TOKEN.into()));
        assert_eq!(state.token_for(SOCKET).as_deref(), Some(TOKEN));
        assert_eq!(state.token_for("ipc:///tmp/kicad/other.sock"), None, "another socket gets no token");
        // the UI picks up a hand-off that arrived before it listened, once
        assert_eq!(state.take_pending().as_deref(), Some(SOCKET));
        assert_eq!(state.take_pending(), None);
        // a newer hand-off replaces the older one
        state.set(Handoff::new("ipc:///tmp/kicad/b.sock".into(), "tok-b".into()));
        assert_eq!(state.token_for(SOCKET), None);
        assert_eq!(state.token_for("ipc:///tmp/kicad/b.sock").as_deref(), Some("tok-b"));
    }

    #[test]
    fn the_handoff_event_carries_the_socket_and_nothing_else() {
        use tauri::Listener;
        let t = TempDir::new("event");
        let dir = handoff_folder(&t);
        let app = tauri::test::mock_builder()
            .manage(HandoffState::default())
            .build(tauri::test::mock_context(tauri::test::noop_assets()))
            .unwrap();
        let (tx, rx) = std::sync::mpsc::channel::<String>();
        let tx = std::sync::Mutex::new(tx);
        app.listen_any(HANDOFF_EVENT, move |e| { let _ = tx.lock().unwrap().send(e.payload().to_string()); });
        let p = write_file(&dir, "kicad-8-1.json", &handoff_text(SOCKET, TOKEN, now()));
        let args = vec!["copperem".to_string(), HANDOFF_ARG.to_string(), p.to_string_lossy().into_owned()];
        on_handoff_args(app.handle(), &args, &dir);
        let payload = rx.recv_timeout(Duration::from_secs(5)).expect("the hand-off event");
        assert!(!payload.contains(TOKEN), "{payload}");
        let v: serde_json::Value = serde_json::from_str(&payload).unwrap();
        assert_eq!(v, serde_json::json!({ "socket": SOCKET }));
        assert!(!p.exists());
        let state = app.state::<HandoffState>();
        assert_eq!(state.token_for(SOCKET).as_deref(), Some(TOKEN));
        // a rejected hand-off emits nothing and keeps the previous one
        let stale = write_file(&dir, "kicad-8-2.json", &handoff_text("ipc:///x", "t2", now() - 120_000));
        let args = vec!["copperem".to_string(), HANDOFF_ARG.to_string(), stale.to_string_lossy().into_owned()];
        on_handoff_args(app.handle(), &args, &dir);
        assert!(rx.recv_timeout(Duration::from_millis(300)).is_err());
        assert_eq!(state.token_for(SOCKET).as_deref(), Some(TOKEN));
    }

    // ---- link process --------------------------------------------------------------------------------------------------

    #[test]
    fn link_env_drops_inherited_tokens_and_adds_the_handoff_token() {
        let vars = vec![
            ("PATH".into(), "/usr/bin".into()),
            ("EMSOLVER_KICAD_TOKEN".into(), "inherited".into()),
            ("KICAD_API_TOKEN".into(), "kicad-env".into()),
            ("emsolver_kicad_token".into(), "lower".into()),
            ("HOME".into(), "/home/z".into()),
        ];
        let names = |v: &[(OsString, OsString)]| v.iter().map(|(k, _)| k.to_string_lossy().into_owned()).collect::<Vec<_>>();
        let mut vars = vars;
        vars.push(("EMSOLVER_KICAD_SOCKET".into(), "ipc:///tmp/inherited.sock".into()));
        let without = link_env(vars.clone(), None);
        assert_eq!(names(&without), ["PATH", "HOME"]);
        let with = link_env(vars, Some((SOCKET, TOKEN)));
        assert_eq!(names(&with), ["PATH", "HOME", TOKEN_ENV, SOCKET_ENV]);
        assert_eq!(with[2].1, OsString::from(TOKEN));
        assert_eq!(with[3].1, OsString::from(SOCKET), "the token's socket travels next to it");
    }

    /// The link process gets the token in its environment and nowhere else (not in its arguments), and only for the
    /// hand-off's socket.
    #[cfg(unix)]
    #[test]
    fn the_link_process_gets_the_token_only_through_its_environment() {
        use tauri_plugin_shell::ShellExt;
        let app = tauri::test::mock_builder()
            .plugin(tauri_plugin_shell::init())
            .build(tauri::test::mock_context(tauri::test::noop_assets()))
            .unwrap();
        let state = HandoffState::default();
        state.set(Handoff::new(SOCKET.into(), TOKEN.into()));
        let script = r#"printf '%s|%s|%s|%s\n' "${EMSOLVER_KICAD_TOKEN-unset}" "$*" "${HOME:+home}" "${EMSOLVER_KICAD_SOCKET-unset}""#;
        let run = |socket: &str| -> String {
            let cmd = app.shell().command("sh").args(["-c", script, "sh", "link"]);
            let cmd = with_link_env(cmd, state.grant_for(socket).as_ref().map(|(s, t)| (s.as_str(), t.as_str())));
            let std_cmd: std::process::Command = with_link_env(
                app.shell().command("sh").args(["-c", script, "sh", "link"]),
                state.grant_for(socket).as_ref().map(|(s, t)| (s.as_str(), t.as_str())),
            )
            .into();
            assert!(std_cmd.get_args().all(|a| !a.to_string_lossy().contains(TOKEN)), "the token is not an argument");
            let link = crate::proc::ChildProc::new(crate::proc::LINK);
            let (tx, rx) = std::sync::mpsc::channel::<(String, serde_json::Value)>();
            let tx = std::sync::Mutex::new(tx);
            let emit: crate::proc::Emit = std::sync::Arc::new(move |n, p| { let _ = tx.lock().unwrap().send((n.to_string(), p)); });
            link.start_with(cmd, emit).unwrap();
            let (name, p) = rx.recv_timeout(Duration::from_secs(10)).unwrap();
            assert_eq!(name, "engine://line");
            p["line"].as_str().unwrap().to_string()
        };
        assert_eq!(run(SOCKET), format!("{TOKEN}|link|home|{SOCKET}"), "the hand-off socket: token and its socket in the env, environment kept");
        assert_eq!(run("ipc:///tmp/kicad/other.sock"), "unset|link|home|unset", "another socket: no token and no socket");
    }

    // ---- plugin folders ----------------------------------------------------------------------------------------------

    fn target(base: &Path, version: &str) -> PathBuf {
        base.join(version).join("plugins").join(PLUGIN_ID)
    }

    #[test]
    fn plugin_dirs_linux_default() {
        let t = TempDir::new("home");
        let home = t.path().join("zoë müller");
        let base = home.join(".local").join("share").join("kicad");
        assert_eq!(plugin_dirs(&env_of(&[]), &home, None, Os::Linux), vec![target(&base, "10.0")]);
        // an empty or relative XDG_DATA_HOME is not used
        assert_eq!(plugin_dirs(&env_of(&[("XDG_DATA_HOME", "")]), &home, None, Os::Linux), vec![target(&base, "10.0")]);
        assert_eq!(plugin_dirs(&env_of(&[("XDG_DATA_HOME", "rel/data")]), &home, None, Os::Linux), vec![target(&base, "10.0")]);
    }

    #[test]
    fn plugin_dirs_xdg_data_home() {
        let t = TempDir::new("xdg");
        let data = t.path().join("data dir");
        let env = env_of(&[("XDG_DATA_HOME", data.to_str().unwrap())]);
        assert_eq!(plugin_dirs(&env, Path::new("/home/z"), None, Os::Linux), vec![target(&data.join("kicad"), "10.0")]);
    }

    #[test]
    fn plugin_dirs_kicad_documents_home_override() {
        // KiCad (common/paths.cpp, getUserDocumentPath): KICAD_DOCUMENTS_HOME replaces the documents folder, and KiCad
        // still appends `kicad` (Linux) or `KiCad` (Windows) and the version.
        let t = TempDir::new("kdh");
        let docs_home = t.path().join("KiCad docs");
        let env = env_of(&[("KICAD_DOCUMENTS_HOME", docs_home.to_str().unwrap()), ("XDG_DATA_HOME", "/ignored")]);
        assert_eq!(plugin_dirs(&env, Path::new("/home/z"), None, Os::Linux), vec![target(&docs_home.join("kicad"), "10.0")]);
        let docs = t.path().join("Documents");
        assert_eq!(
            plugin_dirs(&env, Path::new("/home/z"), Some(&docs), Os::Windows),
            vec![target(&docs_home.join("KiCad"), "10.0")]
        );
        // empty: not set
        let env = env_of(&[("KICAD_DOCUMENTS_HOME", "")]);
        assert_eq!(plugin_dirs(&env, &t.path().join("h"), None, Os::Linux), vec![target(&t.path().join("h/.local/share/kicad"), "10.0")]);
    }

    #[test]
    fn plugin_dirs_windows_redirected_documents() {
        let t = TempDir::new("onedrive");
        let home = t.path().join("Users").join("Zoë");
        let docs = home.join("OneDrive - Contoso").join("Documents");
        assert_eq!(plugin_dirs(&env_of(&[]), &home, Some(&docs), Os::Windows), vec![target(&docs.join("KiCad"), "10.0")]);
        // XDG_DATA_HOME means nothing on Windows; with no known Documents folder, <home>\Documents
        let env = env_of(&[("XDG_DATA_HOME", "/x")]);
        assert_eq!(plugin_dirs(&env, &home, None, Os::Windows), vec![target(&home.join("Documents").join("KiCad"), "10.0")]);
    }

    #[test]
    fn plugin_dirs_every_installed_major() {
        let t = TempDir::new("majors");
        let data = t.path().join("data");
        let base = data.join("kicad");
        for v in ["8.0", "9.0", "9.99", "10.0", "10.99", "11.0", "12.0", "+13.0", "x.0", "100.0"] {
            fs::create_dir_all(base.join(v)).unwrap();
        }
        fs::write(base.join("14.0"), "a file, not a KiCad folder").unwrap();
        let env = env_of(&[("XDG_DATA_HOME", data.to_str().unwrap())]);
        assert_eq!(
            plugin_dirs(&env, Path::new("/home/z"), None, Os::Linux),
            vec![target(&base, "10.0"), target(&base, "11.0"), target(&base, "12.0"), target(&base, "100.0")]
        );
        // only older KiCads installed: KiCad 10's folder
        let t2 = TempDir::new("majors-old");
        fs::create_dir_all(t2.path().join("kicad").join("9.0")).unwrap();
        let env = env_of(&[("XDG_DATA_HOME", t2.path().to_str().unwrap())]);
        assert_eq!(plugin_dirs(&env, Path::new("/home/z"), None, Os::Linux), vec![target(&t2.path().join("kicad"), "10.0")]);
    }

    // ---- install / remove --------------------------------------------------------------------------------------------

    fn shipped_plugin() -> PathBuf { Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("kicad-plugin") }

    #[test]
    fn plugin_json_matches_the_shipped_file() {
        let shipped = fs::read_to_string(shipped_plugin().join("plugin.json")).unwrap();
        assert_eq!(plugin_json(Os::Linux), shipped);
        // Windows: the same file with the launcher's .exe as entrypoint (the rule the plugin.json pytest checks)
        let win = plugin_json(Os::Windows);
        assert_eq!(win, shipped.replace("\"entrypoint\": \"copperem-kicad\"", "\"entrypoint\": \"copperem-kicad.exe\""));
        assert_ne!(win, shipped);
    }

    struct Fixture {
        t: TempDir,
        src: PluginSource,
    }

    fn fixture(tag: &str, os: Os) -> Fixture {
        let t = TempDir::new(tag);
        let bin = t.path().join("Copper EM").join("bin");
        fs::create_dir_all(&bin).unwrap();
        let launcher = bin.join(os.launcher_name());
        fs::write(&launcher, b"#!/bin/sh\nexit 0\n").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&launcher, fs::Permissions::from_mode(0o644)).unwrap();
        }
        let src = PluginSource {
            icons_dir: shipped_plugin().join("icons"),
            launcher,
            app: bin.join("Zoë's CopperEM"),
            handoff_dir: t.path().join("app data").join(HANDOFF_DIR),
            app_id: "dev.copperem.app".into(),
        };
        Fixture { t, src }
    }

    fn entries(dir: &Path) -> Vec<String> {
        let mut v: Vec<String> = fs::read_dir(dir).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into_owned()).collect();
        v.sort();
        v
    }

    #[test]
    fn install_writes_relative_entrypoint_and_launch_json() {
        for os in [Os::Linux, Os::Windows] {
            let f = fixture("install", os);
            let base = f.t.path().join("kicad base");
            let targets = vec![target(&base, "10.0"), target(&base, "11.0")];
            assert_eq!(install(&targets, &f.src, os).unwrap(), targets);
            for t in &targets {
                let plugin: serde_json::Value = serde_json::from_str(&fs::read_to_string(t.join("plugin.json")).unwrap()).unwrap();
                let entry = plugin["actions"][0]["entrypoint"].as_str().unwrap();
                assert_eq!(entry, os.launcher_name());
                assert!(!entry.contains('/') && !entry.contains('\\') && Path::new(entry).is_relative(), "{entry}");
                assert_eq!(fs::read(t.join(entry)).unwrap(), fs::read(&f.src.launcher).unwrap(), "the launcher is a copy");
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    assert_eq!(fs::metadata(t.join(entry)).unwrap().permissions().mode() & 0o777, 0o755);
                }
                let launch: serde_json::Value = serde_json::from_str(&fs::read_to_string(t.join("launch.json")).unwrap()).unwrap();
                assert_eq!(launch, serde_json::json!({
                    "app": f.src.app.to_string_lossy(),
                    "handoff_dir": f.src.handoff_dir.to_string_lossy(),
                    "app_id": "dev.copperem.app",
                }));
                for icon in ICONS {
                    assert_eq!(fs::read(t.join("icons").join(icon)).unwrap(), fs::read(f.src.icons_dir.join(icon)).unwrap());
                }
                assert_eq!(entries(t), [os.launcher_name(), "icons", "launch.json", "plugin.json"]);
                // nothing but the add-on is left in the plugins folder (no staging folder)
                assert_eq!(entries(t.parent().unwrap()), [PLUGIN_ID]);
            }
            assert_eq!(installed(&targets), targets);
        }
    }

    #[test]
    fn install_replaces_an_older_install() {
        let f = fixture("reinstall", Os::current());
        let base = f.t.path().join("kicad");
        let targets = vec![target(&base, "10.0")];
        fs::create_dir_all(targets[0].join("icons")).unwrap();
        fs::write(targets[0].join("plugin.json"), "{\"old\": true}").unwrap();
        fs::write(targets[0].join("stale.txt"), "from an older CopperEM").unwrap();
        fs::write(targets[0].parent().unwrap().join("someone.else.plugin"), "keep").unwrap();
        install(&targets, &f.src, Os::current()).unwrap();
        assert_eq!(fs::read_to_string(targets[0].join("plugin.json")).unwrap(), plugin_json(Os::current()));
        assert!(!targets[0].join("stale.txt").exists(), "the old folder is replaced, not merged");
        assert_eq!(entries(targets[0].parent().unwrap()), [PLUGIN_ID, "someone.else.plugin"]);
    }

    /// Folders an interrupted install could leave, and near-misses that are not ours.
    fn leftovers(plugins: &Path) -> (Vec<PathBuf>, Vec<PathBuf>) {
        let ver = plugins.parent().unwrap();
        let ours = vec![
            plugins.join(format!(".{PLUGIN_ID}.new-1-0")),
            plugins.join(format!(".{PLUGIN_ID}.old-1-1")),
            ver.join(".copperem-plugin-new-1-2"),
            ver.join(".copperem-plugin-old-1-3"),
        ];
        let keep = vec![
            plugins.join(format!(".{PLUGIN_ID}.bak")),
            plugins.join(format!(".{PLUGIN_ID}-other")),
            plugins.join(format!(".{PLUGIN_ID}.newer")),
            plugins.join("other.plugin"),
            ver.join(".copperem-plugin"),
            ver.join(".copperem-plugins-x"),
            ver.join("copperem-plugin-new-9"),
            ver.join("3rdparty"),
        ];
        for d in ours.iter().chain(&keep) {
            fs::create_dir_all(d).unwrap();
            fs::write(d.join("plugin.json"), "{}").unwrap();
        }
        (ours, keep)
    }

    #[test]
    fn install_sweeps_leftover_staging_folders_and_nothing_else() {
        let f = fixture("sweep-install", Os::current());
        let targets = vec![target(&f.t.path().join("kicad"), "10.0")];
        let plugins = targets[0].parent().unwrap().to_path_buf();
        fs::create_dir_all(&plugins).unwrap();
        let (ours, keep) = leftovers(&plugins);
        install(&targets, &f.src, Os::current()).unwrap();
        for d in &ours {
            assert!(!d.exists(), "swept: {}", d.display());
        }
        for d in &keep {
            assert!(d.join("plugin.json").is_file() || d.is_dir(), "kept: {}", d.display());
        }
        assert_eq!(installed(&targets), targets);
    }

    #[test]
    fn remove_sweeps_leftover_staging_folders_and_nothing_else() {
        let f = fixture("sweep-remove", Os::current());
        let targets = vec![target(&f.t.path().join("kicad"), "10.0")];
        install(&targets, &f.src, Os::current()).unwrap();
        let plugins = targets[0].parent().unwrap().to_path_buf();
        let (ours, keep) = leftovers(&plugins);
        assert_eq!(remove(&targets).unwrap(), targets);
        for d in &ours {
            assert!(!d.exists(), "swept: {}", d.display());
        }
        for d in &keep {
            assert!(d.is_dir(), "kept: {}", d.display());
        }
        // with no add-on left, remove still sweeps what an interrupted install left
        let (ours, keep) = leftovers(&plugins);
        assert_eq!(remove(&targets).unwrap(), Vec::<PathBuf>::new());
        assert!(ours.iter().all(|d| !d.exists()) && keep.iter().all(|d| d.is_dir()));
    }

    #[test]
    fn a_stage_never_sits_inside_the_plugins_folder() {
        let f = fixture("stage-outside", Os::current());
        let tg = target(&f.t.path().join("kicad"), "10.0");
        let ver = tg.parent().unwrap().parent().unwrap().to_path_buf();
        // the stage and the parked old folder are beside `plugins/` (same filesystem, never scanned by KiCad)
        for kind in ["new", "old"] {
            let p = staging(&tg, kind, "7-1");
            assert_eq!(p.parent().unwrap(), ver);
            assert!(p.file_name().unwrap().to_string_lossy().starts_with(".copperem-plugin-"), "{}", p.display());
            assert!(!p.file_name().unwrap().to_string_lossy().contains(PLUGIN_ID), "never carries our identifier");
        }
        // an install that dies half-way (the launcher vanishes after the checks) leaves nothing in `plugins/`...
        let mut src = fixture("stage-outside-src", Os::current()).src;
        src.launcher = f.t.path().join("gone");
        let stage = staging(&tg, "new", "7-2");
        fs::create_dir_all(&ver).unwrap();
        write_folder(&stage, &src, Os::current(), "{}").unwrap_err();
        // ...and its stage has no plugin.json yet: plugin.json is written last
        assert!(stage.join("icons").is_dir() && !stage.join("plugin.json").exists(), "{:?}", entries(&stage));
        assert_eq!(entries(&ver), [stage.file_name().unwrap().to_string_lossy().into_owned()]);
        // the next install sweeps it
        install(&[tg.clone()], &f.src, Os::current()).unwrap();
        assert_eq!(entries(&ver), ["plugins"]);
    }

    #[test]
    fn install_without_the_launcher_writes_nothing() {
        let mut f = fixture("nolauncher", Os::current());
        f.src.launcher = f.t.path().join("missing").join(Os::current().launcher_name());
        let base = f.t.path().join("kicad");
        let targets = vec![target(&base, "10.0")];
        let e = install(&targets, &f.src, Os::current()).unwrap_err();
        assert!(e.contains("launcher") && e.contains(&*f.src.launcher.to_string_lossy()), "{e}");
        assert!(!base.exists(), "nothing was written");
        // an older install is left as it was
        fs::create_dir_all(&targets[0]).unwrap();
        fs::write(targets[0].join("plugin.json"), "old").unwrap();
        install(&targets, &f.src, Os::current()).unwrap_err();
        assert_eq!(fs::read_to_string(targets[0].join("plugin.json")).unwrap(), "old");
        assert_eq!(entries(targets[0].parent().unwrap()), [PLUGIN_ID]);
    }

    /// The whole chain with the real launcher (`binaries/copperem-kicad-<triple>`, which the build needs anyway): install,
    /// then run the installed launcher as KiCad does (its folder as working directory, socket and token in its
    /// environment); the app it starts gets `--kicad-handoff <file>` and `read_handoff` takes the token from that file.
    #[cfg(unix)]
    #[test]
    fn the_installed_launcher_hands_off_to_the_app() {
        use std::os::unix::fs::PermissionsExt;
        let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("binaries").join(format!("copperem-kicad-{}", env!("TAURI_ENV_TARGET_TRIPLE")));
        let mut f = fixture("chain", Os::Linux);
        f.src.launcher = real;
        // the "app": records its arguments next to itself
        let app = f.t.path().join("Copper EM").join("bin").join("copperem app");
        fs::write(&app, "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$(dirname \"$0\")/args.txt.tmp\" && mv \"$(dirname \"$0\")/args.txt.tmp\" \"$(dirname \"$0\")/args.txt\"\n").unwrap();
        fs::set_permissions(&app, fs::Permissions::from_mode(0o755)).unwrap();
        f.src.app = app.clone();
        f.src.handoff_dir = handoff_folder(&f.t);
        let targets = vec![target(&f.t.path().join("kicad"), "10.0")];
        install(&targets, &f.src, Os::Linux).unwrap();
        // A desktop session has XDG_RUNTIME_DIR (the launcher uses <runtime>/<app id>/kicad-handoff), some sessions do
        // not (the local data folder). The launcher's environment is set here, never inherited: a runner or developer
        // session has its own XDG_RUNTIME_DIR, which would decide the case and receive the file.
        let runtime = f.t.path().join("runtime");
        fs::create_dir_all(&runtime).unwrap();
        fs::set_permissions(&runtime, fs::Permissions::from_mode(0o700)).unwrap();
        let local_data = f.src.handoff_dir.parent().unwrap().to_path_buf();
        for runtime_dir in [Some(runtime.clone()), None] {
            let args_file = app.parent().unwrap().join("args.txt");
            let _ = fs::remove_file(&args_file);
            let mut cmd = std::process::Command::new(targets[0].join(Os::Linux.launcher_name()));
            cmd.current_dir(&targets[0]).env("KICAD_API_SOCKET", SOCKET).env("KICAD_API_TOKEN", TOKEN);
            match &runtime_dir {
                Some(r) => cmd.env("XDG_RUNTIME_DIR", r),
                None => cmd.env_remove("XDG_RUNTIME_DIR"),
            };
            // The launcher was just copied: a process another test thread forked meanwhile holds the copy's write handle
            // until it execs (milliseconds), and executing the copy then fails with ETXTBSY. Those forks are the code under
            // test, so they cannot share a lock with this copy; only that error is retried, briefly.
            let t0 = std::time::Instant::now();
            let status = loop {
                match cmd.status() {
                    Err(e) if e.kind() == std::io::ErrorKind::ExecutableFileBusy && t0.elapsed() < Duration::from_secs(5) => {
                        std::thread::sleep(Duration::from_millis(20))
                    }
                    r => break r.unwrap(),
                }
            };
            assert!(status.success(), "{runtime_dir:?}");
            let t0 = std::time::Instant::now();
            while !args_file.exists() {
                assert!(t0.elapsed() < Duration::from_secs(10), "the launcher did not start the app ({runtime_dir:?})");
                std::thread::sleep(Duration::from_millis(20));
            }
            let args: Vec<String> = fs::read_to_string(&args_file).unwrap().lines().map(str::to_string).collect();
            assert_eq!(args.len(), 2, "{args:?}");
            assert!(args.iter().all(|a| !a.contains(TOKEN)), "{args:?}");
            let path = parse_handoff_arg(&args).unwrap();
            // the folders the app reads from (handoff_dirs), with the environment the launcher shares with the app
            let env = |k: &str| (k == "XDG_RUNTIME_DIR").then(|| runtime_dir.as_ref().map(|r| r.display().to_string())).flatten();
            let mine = handoff_dir_for(Os::Linux, &env, &f.src.app_id, &local_data);
            let expected = match &runtime_dir {
                Some(r) => r.join(&f.src.app_id).join(HANDOFF_DIR),
                None => f.src.handoff_dir.clone(),
            };
            assert_eq!(mine, expected);
            let dirs = [mine, f.src.handoff_dir.clone()];
            let dir = handoff_dir_of(&path, &dirs);
            assert_eq!(dir, expected.as_path(), "{path:?}");
            let h = read_handoff(&path, dir, now()).unwrap();
            assert_eq!((h.socket.as_str(), h.token()), (SOCKET, TOKEN));
            assert!(!path.exists());
        }
    }

    #[allow(non_snake_case)]
    #[test]
    fn appimage_uses_APPIMAGE_only_for_a_real_appimage() {
        let tmp = Path::new("/tmp");
        let image = "/home/z/Apps/CopperEM.AppImage";
        let exe = Path::new("/tmp/.mount_CopperXYZ/usr/bin/copperem");
        // a real AppImage: mounted under the temp folder (APPDIR is the mount, as AppRun sets it)
        assert_eq!(app_path(&env_of(&[("APPIMAGE", image)]), exe, tmp), PathBuf::from(image));
        assert_eq!(app_path(&env_of(&[("APPIMAGE", image), ("APPDIR", "/tmp/.mount_CopperXYZ")]), exe, tmp), PathBuf::from(image));
        // under APPDIR, wherever the mount is
        let exe2 = Path::new("/run/user/1000/.mount_C1/usr/bin/copperem");
        assert_eq!(app_path(&env_of(&[("APPIMAGE", image), ("APPDIR", "/run/user/1000/.mount_C1")]), exe2, tmp), PathBuf::from(image));
        // inherited from another AppImage (KiCad's, say): an unrelated exe is this executable
        let unrelated = Path::new("/opt/copperem/copperem");
        let kicad = "/home/z/Apps/KiCad.AppImage";
        assert_eq!(app_path(&env_of(&[("APPIMAGE", kicad)]), unrelated, tmp), unrelated.to_path_buf());
        assert_eq!(app_path(&env_of(&[("APPIMAGE", kicad), ("APPDIR", "/tmp/.mount_KiCadAB")]), unrelated, tmp), unrelated.to_path_buf());
        // a look-alike folder is no mount, and a root APPDIR covers nothing
        assert_eq!(app_path(&env_of(&[("APPIMAGE", kicad)]), Path::new("/tmp/mount_x/copperem"), tmp), PathBuf::from("/tmp/mount_x/copperem"));
        assert_eq!(app_path(&env_of(&[("APPIMAGE", kicad), ("APPDIR", "/")]), unrelated, tmp), unrelated.to_path_buf());
        assert_eq!(app_path(&env_of(&[]), exe, tmp), exe.to_path_buf());
        assert_eq!(app_path(&env_of(&[("APPIMAGE", "")]), exe, tmp), exe.to_path_buf());
    }

    #[test]
    fn remove_deletes_only_our_folder() {
        let f = fixture("remove", Os::current());
        let base = f.t.path().join("kicad");
        let targets = vec![target(&base, "10.0"), target(&base, "11.0")];
        install(&targets[..1], &f.src, Os::current()).unwrap();
        let plugins = targets[0].parent().unwrap().to_path_buf();
        fs::create_dir_all(plugins.join("other.plugin")).unwrap();
        fs::write(plugins.join("other.plugin").join("plugin.json"), "{}").unwrap();
        fs::create_dir_all(plugins.join("dev.copperem.kicad.bak")).unwrap();
        fs::write(plugins.join("notes.txt"), "keep").unwrap();
        // the same name outside the computed folders is not ours to delete
        let elsewhere = f.t.path().join("elsewhere").join(PLUGIN_ID);
        fs::create_dir_all(&elsewhere).unwrap();

        assert_eq!(remove(&targets).unwrap(), vec![targets[0].clone()], "11.0 had nothing to remove");
        assert!(!targets[0].exists());
        assert_eq!(entries(&plugins), ["dev.copperem.kicad.bak", "notes.txt", "other.plugin"]);
        assert!(elsewhere.exists());
        assert_eq!(installed(&targets), Vec::<PathBuf>::new());
        // a target not named dev.copperem.kicad is never deleted
        assert_eq!(remove(&[plugins.join("other.plugin")]).unwrap(), Vec::<PathBuf>::new());
        assert!(plugins.join("other.plugin").exists());
        assert_eq!(remove(&targets).unwrap(), Vec::<PathBuf>::new(), "removing twice is fine");
    }

    #[cfg(unix)]
    #[test]
    fn remove_takes_a_symlinked_folder_away_but_not_its_target() {
        let t = TempDir::new("remove-link");
        let dev = t.path().join("my checkout");
        fs::create_dir_all(&dev).unwrap();
        fs::write(dev.join("plugin.json"), "{}").unwrap();
        let tg = target(&t.path().join("kicad"), "10.0");
        fs::create_dir_all(tg.parent().unwrap()).unwrap();
        std::os::unix::fs::symlink(&dev, &tg).unwrap();
        assert_eq!(remove(&[tg.clone()]).unwrap(), vec![tg.clone()]);
        assert!(fs::symlink_metadata(&tg).is_err());
        assert!(dev.join("plugin.json").exists());
    }

    // ---- single instance ---------------------------------------------------------------------------------------------

    #[test]
    fn single_instance_needs_a_session_bus() {
        let sockets = |pairs: &[(&str, &str)], uid| session_bus_sockets(&env_of(pairs), uid);
        let path = |p: &str| BusSocket::Path(PathBuf::from(p));
        // where zbus looks when DBUS_SESSION_BUS_ADDRESS is unset (or empty): $XDG_RUNTIME_DIR/bus, else /run/user/<uid>/bus
        assert_eq!(sockets(&[], 1000), Some(vec![path("/run/user/1000/bus")]));
        assert_eq!(sockets(&[("DBUS_SESSION_BUS_ADDRESS", "")], 7), Some(vec![path("/run/user/7/bus")]));
        assert_eq!(sockets(&[("XDG_RUNTIME_DIR", "/rt")], 1000), Some(vec![path("/rt/bus")]));
        // the address's unix sockets, escapes decoded, every entry
        let addr = |a: &str| sockets(&[("DBUS_SESSION_BUS_ADDRESS", a), ("XDG_RUNTIME_DIR", "/rt")], 7);
        assert_eq!(addr("unix:path=/tmp/dbus-x,guid=abc"), Some(vec![path("/tmp/dbus-x")]));
        assert_eq!(addr("unix:abstract=/tmp/dbus-Ab,guid=1"), Some(vec![BusSocket::Abstract(b"/tmp/dbus-Ab".to_vec())]));
        assert_eq!(addr("unix:path=/a%20b;unix:path=/c"), Some(vec![path("/a b"), path("/c")]));
        // an address this check cannot judge is left to the plugin
        assert_eq!(addr("tcp:host=localhost,port=4"), None);
        assert_eq!(addr("unix:runtime=yes"), None);
        assert_eq!(addr("unix:path=/a;tcp:host=h,port=1"), None);
        // available when any socket answers
        let none = |_: &BusSocket| false;
        let only = |want: BusSocket| move |s: &BusSocket| *s == want;
        assert!(!session_bus_available(&env_of(&[]), 1000, &none));
        assert!(session_bus_available(&env_of(&[]), 1000, &only(path("/run/user/1000/bus"))));
        assert!(!session_bus_available(&env_of(&[]), 1001, &only(path("/run/user/1000/bus"))));
        assert!(session_bus_available(&env_of(&[("DBUS_SESSION_BUS_ADDRESS", "unix:path=/a;unix:path=/b")]), 1, &only(path("/b"))));
        assert!(session_bus_available(&env_of(&[("DBUS_SESSION_BUS_ADDRESS", "tcp:host=h,port=1")]), 1000, &none));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn the_bus_probe_connects_to_a_listening_socket_only() {
        use std::os::linux::net::SocketAddrExt;
        use std::os::unix::net::{SocketAddr, UnixListener};
        let t = TempDir::new("bus");
        let p = t.path().join("bus");
        assert!(!bus_reachable(&BusSocket::Path(p.clone())), "no socket");
        let listener = UnixListener::bind(&p).unwrap();
        assert!(bus_reachable(&BusSocket::Path(p.clone())));
        drop(listener);
        assert!(p.exists() && !bus_reachable(&BusSocket::Path(p.clone())), "a stale socket file");
        let name = format!("copperem-bus-probe-test-{}", std::process::id()).into_bytes();
        assert!(!bus_reachable(&BusSocket::Abstract(name.clone())));
        let listener = UnixListener::bind_addr(&SocketAddr::from_abstract_name(&name).unwrap()).unwrap();
        assert!(bus_reachable(&BusSocket::Abstract(name)));
        drop(listener);
    }

    // ---- final review: the hand-off folder on local storage, the start-up sweep, exact pins ------------------------

    const APP_ID: &str = "dev.copperem.app";

    #[test]
    fn handoff_dir_on_windows_is_local_app_data_not_roaming() {
        let local = PathBuf::from("C:\\Users\\Zoë Müller\\AppData\\Local").join(APP_ID);
        let env = env_of(&[("APPDATA", "C:\\Users\\Zoë Müller\\AppData\\Roaming"), ("XDG_RUNTIME_DIR", "/run/user/1000")]);
        assert_eq!(handoff_dir_for(Os::Windows, &env, APP_ID, &local), local.join(HANDOFF_DIR));
    }

    #[test]
    fn handoff_dir_on_linux_is_the_runtime_dir_when_set() {
        // paths absolute on the host running the test: "/run/user/1000" is not absolute on Windows (no drive)
        let t = TempDir::new("rt");
        let runtime = t.path().join("run").join("user").join("1000");
        let local = t.path().join("home").join(APP_ID);
        let env = env_of(&[("XDG_RUNTIME_DIR", runtime.to_str().unwrap())]);
        assert_eq!(handoff_dir_for(Os::Linux, &env, APP_ID, &local), runtime.join(APP_ID).join(HANDOFF_DIR));
    }

    #[test]
    fn handoff_dir_on_linux_without_a_runtime_dir_is_the_local_data_dir() {
        let local = PathBuf::from("/home/u/.local/share").join(APP_ID);
        for pairs in [vec![], vec![("XDG_RUNTIME_DIR", "")], vec![("XDG_RUNTIME_DIR", "run/user/1000")]] {
            let env = env_of(&pairs);
            assert_eq!(handoff_dir_for(Os::Linux, &env, APP_ID, &local), local.join(HANDOFF_DIR), "{pairs:?}");
        }
    }

    #[test]
    fn a_handoff_is_read_from_the_runtime_dir_or_the_local_fallback_and_nowhere_else() {
        let t = TempDir::new("two-dirs");
        let runtime = t.path().join("run").join(APP_ID).join(HANDOFF_DIR);
        let local = handoff_folder(&t);
        fs::create_dir_all(&runtime).unwrap();
        let dirs = [runtime.clone(), local.clone()];
        let in_run = write_file(&runtime, "kicad-1-1.json", "{}");
        let in_local = write_file(&local, "kicad-2-2.json", "{}");
        let elsewhere = t.path().join("roaming");
        fs::create_dir_all(&elsewhere).unwrap();
        let roaming = write_file(&elsewhere, "kicad-3-3.json", "{}");
        assert_eq!(handoff_dir_of(&in_run, &dirs), runtime.as_path());
        // a launch.json from an older install (no app_id), or a launcher without XDG_RUNTIME_DIR, wrote here
        assert_eq!(handoff_dir_of(&in_local, &dirs), local.as_path());
        // anywhere else is refused against the first folder (and the file is left alone)
        assert_eq!(handoff_dir_of(&roaming, &dirs), runtime.as_path());
        assert!(read_handoff(&roaming, handoff_dir_of(&roaming, &dirs), now()).unwrap_err().contains("not in the hand-off folder"));
        assert!(roaming.exists());
    }

    #[test]
    fn launch_json_names_the_app_id_and_the_local_fallback_folder() {
        let doc: serde_json::Value =
            serde_json::from_str(&launch_json(Path::new("/opt/CopperEM/copperem"), Path::new("/home/u/.local/share/dev.copperem.app/kicad-handoff"), APP_ID).unwrap()).unwrap();
        assert_eq!(doc, serde_json::json!({
            "app": "/opt/CopperEM/copperem",
            "handoff_dir": "/home/u/.local/share/dev.copperem.app/kicad-handoff",
            "app_id": APP_ID,
        }));
    }

    fn age(p: &Path, secs: u64) {
        let f = fs::File::options().write(true).open(p).unwrap();
        f.set_modified(std::time::SystemTime::now() - Duration::from_secs(secs)).unwrap();
    }

    #[test]
    fn sweep_removes_only_old_handoff_files() {
        let t = TempDir::new("sweep");
        let dir = handoff_folder(&t);
        let old = write_file(&dir, "kicad-1-1.json", &handoff_text(SOCKET, TOKEN, 1));
        let fresh = write_file(&dir, "kicad-2-2.json", &handoff_text(SOCKET, TOKEN, now()));
        let other = write_file(&dir, "settings.json", "{}");
        let text = write_file(&dir, "kicad-3-3.txt", "x");
        for p in [&old, &other, &text] {
            age(p, 120);
        }
        age(&fresh, 10);
        assert_eq!(sweep_handoffs(&dir, std::time::SystemTime::now()), vec![old.clone()]);
        assert!(!old.exists(), "an unread hand-off older than 60 s is swept");
        assert!(fresh.exists() && other.exists() && text.exists(), "a fresh one, and names that are not hand-offs, stay");
        assert!(sweep_handoffs(&t.path().join("no such folder"), std::time::SystemTime::now()).is_empty());
    }

    #[test]
    fn sweep_logs_no_content() {
        let t = TempDir::new("sweep-log");
        let dir = handoff_folder(&t);
        let old = write_file(&dir, "kicad-9-9.json", &handoff_text(SOCKET, TOKEN, 1));
        age(&old, 3600);
        let line = sweep_line(&dir, &sweep_handoffs(&dir, std::time::SystemTime::now())).unwrap();
        assert!(line.contains("1 unread KiCad hand-off file") && line.contains(&dir.display().to_string()), "{line}");
        assert!(!line.contains(TOKEN) && !line.contains(SOCKET), "{line}");
        assert_eq!(sweep_line(&dir, &[]), None);
    }

    #[test]
    fn tauri_crates_are_pinned_exactly() {
        let manifest = include_str!("../Cargo.toml");
        let deps: Vec<&str> = manifest.lines().filter(|l| l.starts_with("tauri")).collect();
        assert!(deps.iter().any(|l| l.starts_with("tauri-plugin-single-instance")), "{deps:?}");
        for l in deps {
            let version = l.split('"').nth(1).unwrap_or("");
            assert!(version.starts_with('='), "not pinned exactly: {l}");
        }
    }
}
