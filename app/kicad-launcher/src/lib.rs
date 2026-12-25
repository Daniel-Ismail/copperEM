//! Testable parts of the KiCad launcher. std only.
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

pub const SPAWN_ERR_PREFIX: &str = "cannot start";

#[derive(Debug, Clone, PartialEq)]
pub struct Launch {
    pub app: PathBuf,
    /// The app's local (non-roaming) hand-off folder; used as is unless [`handoff_dir`] picks the runtime dir.
    pub handoff_dir: PathBuf,
    /// The app's identifier (e.g. `dev.copperem.app`); absent in a launch.json written by an older install.
    pub app_id: Option<String>,
}

// ---- minimal JSON reader (launch.json is our own file) ----

#[derive(Debug)]
enum Json {
    Str(String),
    Obj(Vec<(String, Json)>),
    Other,
}

struct P<'a> {
    s: &'a [u8],
    i: usize,
}

impl<'a> P<'a> {
    fn ws(&mut self) {
        while self.i < self.s.len() && matches!(self.s[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }
    fn eat(&mut self, c: u8) -> Result<(), String> {
        self.ws();
        if self.s.get(self.i) == Some(&c) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("invalid JSON: expected '{}' at byte {}", c as char, self.i))
        }
    }
    fn hex4(&mut self) -> Result<u32, String> {
        let h = self.s.get(self.i..self.i + 4).ok_or("invalid JSON: short \\u escape")?;
        let h = std::str::from_utf8(h).map_err(|_| "invalid JSON: bad \\u escape")?;
        let v = u32::from_str_radix(h, 16).map_err(|_| "invalid JSON: bad \\u escape")?;
        self.i += 4;
        Ok(v)
    }
    fn string(&mut self) -> Result<String, String> {
        self.eat(b'"')?;
        let mut out: Vec<u8> = Vec::new();
        loop {
            let c = *self.s.get(self.i).ok_or("invalid JSON: unterminated string")?;
            self.i += 1;
            match c {
                b'"' => break,
                b'\\' => {
                    let e = *self.s.get(self.i).ok_or("invalid JSON: unterminated escape")?;
                    self.i += 1;
                    let ch = match e {
                        b'"' => '"',
                        b'\\' => '\\',
                        b'/' => '/',
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let hi = self.hex4()?;
                            let cp = if (0xD800..0xDC00).contains(&hi) {
                                if self.s.get(self.i) == Some(&b'\\') && self.s.get(self.i + 1) == Some(&b'u') {
                                    self.i += 2;
                                    let lo = self.hex4()?;
                                    if !(0xDC00..0xE000).contains(&lo) {
                                        return Err("invalid JSON: bad surrogate pair".into());
                                    }
                                    0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00)
                                } else {
                                    return Err("invalid JSON: lone surrogate".into());
                                }
                            } else if (0xDC00..0xE000).contains(&hi) {
                                return Err("invalid JSON: lone surrogate".into());
                            } else {
                                hi
                            };
                            char::from_u32(cp).ok_or("invalid JSON: bad code point")?
                        }
                        _ => return Err("invalid JSON: bad escape".into()),
                    };
                    let mut b = [0u8; 4];
                    out.extend_from_slice(ch.encode_utf8(&mut b).as_bytes());
                }
                _ => out.push(c),
            }
        }
        String::from_utf8(out).map_err(|_| "invalid JSON: not UTF-8".to_string())
    }
    fn value(&mut self, depth: u32) -> Result<Json, String> {
        if depth > 32 {
            return Err("invalid JSON: nested too deep".into());
        }
        self.ws();
        match self.s.get(self.i) {
            Some(b'"') => Ok(Json::Str(self.string()?)),
            Some(b'{') => {
                self.i += 1;
                let mut v = Vec::new();
                self.ws();
                if self.s.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(Json::Obj(v));
                }
                loop {
                    self.ws();
                    let k = self.string()?;
                    self.eat(b':')?;
                    v.push((k, self.value(depth + 1)?));
                    self.ws();
                    match self.s.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(Json::Obj(v));
                        }
                        _ => return Err("invalid JSON: expected ',' or '}'".into()),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                self.ws();
                if self.s.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(Json::Other);
                }
                loop {
                    self.value(depth + 1)?;
                    self.ws();
                    match self.s.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(Json::Other);
                        }
                        _ => return Err("invalid JSON: expected ',' or ']'".into()),
                    }
                }
            }
            Some(_) => {
                // number / true / false / null: skip the token
                let st = self.i;
                while self.i < self.s.len() && !matches!(self.s[self.i], b',' | b'}' | b']' | b' ' | b'\t' | b'\n' | b'\r') {
                    self.i += 1;
                }
                if st == self.i {
                    return Err("invalid JSON: unexpected character".into());
                }
                Ok(Json::Other)
            }
            None => Err("invalid JSON: unexpected end".into()),
        }
    }
}

/// Parse `launch.json`: `app` must be an absolute path to an existing file, `handoff_dir` an absolute path,
/// `app_id` (optional) a plain folder name.
pub fn parse_launch_json(text: &str) -> Result<Launch, String> {
    let mut p = P { s: text.trim_start_matches('\u{feff}').as_bytes(), i: 0 };
    let root = p.value(0)?;
    p.ws();
    if p.i != p.s.len() {
        return Err("invalid JSON: trailing characters".into());
    }
    let Json::Obj(fields) = root else { return Err("launch.json is not an object".into()) };
    let get = |name: &str| -> Result<String, String> {
        match fields.iter().rev().find(|(k, _)| k == name) {
            Some((_, Json::Str(s))) => Ok(s.clone()),
            Some(_) => Err(format!("launch.json: \"{name}\" is not a string")),
            None => Err(format!("launch.json: \"{name}\" is missing")),
        }
    };
    let app = PathBuf::from(get("app")?);
    let handoff_dir = PathBuf::from(get("handoff_dir")?);
    if !app.is_absolute() {
        return Err(format!("launch.json: \"app\" is not an absolute path ({})", app.display()));
    }
    if !app.is_file() {
        return Err(format!("launch.json: \"app\" does not exist ({})", app.display()));
    }
    if !handoff_dir.is_absolute() {
        return Err(format!("launch.json: \"handoff_dir\" is not an absolute path ({})", handoff_dir.display()));
    }
    let app_id = match fields.iter().any(|(k, _)| k == "app_id") {
        false => None,
        true => {
            let id = get("app_id")?;
            if id.is_empty() || id == "." || id.contains("..") || id.contains(['/', '\\']) {
                return Err(format!("launch.json: \"app_id\" is not a plain folder name ({id})"));
            }
            Some(id)
        }
    };
    Ok(Launch { app, handoff_dir, app_id })
}

/// The hand-off folder, decided as the app decides it (`kicad.rs` `handoff_dir_for`): on Linux and other unix
/// `$XDG_RUNTIME_DIR/<app id>/kicad-handoff` when that variable is an absolute path (local, per-user, tmpfs);
/// otherwise the local data folder launch.json names (`%LOCALAPPDATA%\<app id>\kicad-handoff` on Windows).
pub fn handoff_dir(launch: &Launch, env: &dyn Fn(&str) -> Option<String>, unix: bool) -> PathBuf {
    if unix {
        if let (Some(id), Some(xdg)) = (&launch.app_id, env("XDG_RUNTIME_DIR")) {
            let xdg = PathBuf::from(xdg);
            if xdg.is_absolute() {
                return xdg.join(id).join("kicad-handoff");
            }
        }
    }
    launch.handoff_dir.clone()
}

/// JSON string escaping for the hand-off file (quotes, backslashes, control characters).
pub fn json_escape(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o
}

pub fn handoff_json(socket: &str, token: &str, now_ms: u128) -> String {
    format!(
        "{{\"socket\":\"{}\",\"token\":\"{}\",\"written_at_ms\":{}}}",
        json_escape(socket),
        json_escape(token),
        now_ms
    )
}

#[cfg(unix)]
fn prepare_dir(dir: &Path) -> Result<(), String> {
    use std::os::unix::fs::{DirBuilderExt, MetadataExt};
    extern "C" {
        fn geteuid() -> u32;
    }
    let private = |what: String| format!("hand-off folder {} is not private{what}", dir.display());
    if !dir.exists() {
        if let Some(parent) = dir.parent() {
            std::fs::create_dir_all(parent).map_err(|e| format!("cannot create {}: {e}", parent.display()))?;
        }
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(dir)
            .or_else(|e| if e.kind() == std::io::ErrorKind::AlreadyExists { Ok(()) } else { Err(e) })
            .map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    let md = std::fs::metadata(dir).map_err(|e| format!("cannot inspect {}: {e}", dir.display()))?;
    // SAFETY: geteuid has no arguments and cannot fail.
    let me = unsafe { geteuid() };
    if !md.is_dir() || md.uid() != me || md.mode() & 0o077 != 0 {
        return Err(private(String::new()));
    }
    Ok(())
}

#[cfg(not(unix))]
fn prepare_dir(dir: &Path) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))
}

/// Write `<dir>/kicad-<pid>-<now_ms>.json` (new file only, mode 0600 on Unix). Errors never include the contents.
pub fn write_handoff(dir: &Path, socket: &str, token: &str, now_ms: u128) -> Result<PathBuf, String> {
    prepare_dir(dir)?;
    let path = dir.join(format!("kicad-{}-{}.json", std::process::id(), now_ms));
    let mut o = OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    let mut f = o.open(&path).map_err(|e| format!("cannot create {}: {e}", path.display()))?;
    if let Err(e) = f.write_all(handoff_json(socket, token, now_ms).as_bytes()).and_then(|_| f.flush()) {
        drop(f);
        let _ = std::fs::remove_file(&path); // the token must not outlive a failed launch
        return Err(format!("cannot write {}: {e}", path.display()));
    }
    Ok(path)
}

/// The detached command that starts the app. Exactly two arguments, no token in argv or env.
pub fn app_command(launch: &Launch, handoff: &Path) -> Command {
    app_command_with(launch, handoff, true)
}

pub fn app_command_with(launch: &Launch, handoff: &Path, breakaway: bool) -> Command {
    let mut c = Command::new(&launch.app);
    c.arg("--kicad-handoff")
        .arg(handoff)
        .env_remove("KICAD_API_TOKEN")
        .env_remove("KICAD_API_SOCKET")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        extern "C" {
            fn setsid() -> i32;
        }
        let _ = breakaway;
        // SAFETY: setsid is async-signal-safe and allowed between fork and exec.
        unsafe {
            c.pre_exec(|| {
                setsid();
                Ok(())
            });
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // KiCad starts the launcher in the plugin's folder. Windows does not let anyone delete or rename a folder that is some
        // process's working directory, so CopperEM must not inherit it: it could not remove or update its own plugin.
        if let Some(dir) = launch.app.parent() {
            c.current_dir(dir);
        }
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;
        let mut flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP;
        if breakaway {
            flags |= CREATE_BREAKAWAY_FROM_JOB;
        }
        c.creation_flags(flags);
    }
    c
}

/// Windows: the launcher's own stdin/stdout/stderr came from KiCad and are inheritable, and CreateProcess hands every
/// inheritable handle to the child even when its stdio is NUL, so CopperEM would hold KiCad's plugin pipes open for as
/// long as it runs (KiCad, or any caller reading them, never sees them close). Clearing the inherit flag keeps them in the
/// launcher, which exits right after the spawn; it can still write its own errors. Elsewhere this does nothing: on Unix
/// the child's 0-2 are replaced by /dev/null and every other descriptor Rust opens is close-on-exec.
pub fn keep_std_handles_from_children() {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        #[link(name = "kernel32")]
        extern "system" {
            fn GetStdHandle(which: u32) -> *mut c_void;
            fn SetHandleInformation(handle: *mut c_void, mask: u32, flags: u32) -> i32;
        }
        const STD_INPUT_HANDLE: u32 = -10i32 as u32;
        const STD_OUTPUT_HANDLE: u32 = -11i32 as u32;
        const STD_ERROR_HANDLE: u32 = -12i32 as u32;
        const HANDLE_FLAG_INHERIT: u32 = 0x1;
        for which in [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE] {
            // SAFETY: GetStdHandle takes a constant and returns a handle, null or INVALID_HANDLE_VALUE (-1);
            // SetHandleInformation only changes the handle's flags and is skipped for the other two.
            unsafe {
                let h = GetStdHandle(which);
                if !h.is_null() && h as isize != -1 {
                    SetHandleInformation(h, HANDLE_FLAG_INHERIT, 0);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn exe() -> String {
        std::env::current_exe().unwrap().to_string_lossy().into_owned()
    }

    /// An absolute path on this platform: `/a/b` is not absolute on Windows, which needs a drive.
    fn abs(rel: &str) -> PathBuf {
        if cfg!(windows) { PathBuf::from(format!("C:\\{}", rel.replace('/', "\\"))) } else { PathBuf::from(format!("/{rel}")) }
    }

    #[test]
    fn parses_launch_json_with_spaces_and_unicode() {
        let app = exe();
        let hd = if cfg!(windows) { "C:\\Users\\Zoë Müller\\App Data\\h" } else { "/home/zoë müller/app data/h" };
        let j = format!(
            "{{\"extra\": [1, {{\"a\": null}}], \"app\": \"{}\", \"handoff_dir\": \"{}\", \"n\": 1.5e3}}",
            json_escape(&app),
            json_escape(hd)
        );
        let l = parse_launch_json(&j).unwrap();
        assert_eq!(l.app, PathBuf::from(&app));
        assert_eq!(l.handoff_dir, PathBuf::from(hd));
        // escapes: \/ , \u00eb, surrogate pair
        let j = format!("{{\"app\": {:?}, \"handoff_dir\": \"{}\"}}", app, if cfg!(windows) { "C:\\\\x\\u00eb\\ud83d\\ude00\\/y" } else { "/x\\u00eb\\ud83d\\ude00\\/y" });
        let l = parse_launch_json(&j).unwrap_or_else(|e| panic!("{e}"));
        assert!(l.handoff_dir.to_string_lossy().contains("x\u{eb}\u{1F600}/y"));
        assert!(parse_launch_json("{\"app\": \"\\ud83d\", \"handoff_dir\": \"/x\"}").is_err());
    }

    #[test]
    fn rejects_relative_app_path() {
        let e = parse_launch_json("{\"app\": \"copperem\", \"handoff_dir\": \"/x\"}").unwrap_err();
        assert!(e.contains("\"app\""), "{e}");
        let j = format!("{{\"app\": \"{}\", \"handoff_dir\": \"rel\"}}", json_escape(&exe()));
        assert!(parse_launch_json(&j).unwrap_err().contains("handoff_dir"));
        let j = format!("{{\"app\": \"{}\"}}", json_escape(&exe()));
        assert!(parse_launch_json(&j).unwrap_err().contains("missing"));
        assert!(parse_launch_json("{").is_err());
    }

    #[test]
    fn handoff_json_escapes_quotes_and_backslashes() {
        let s = handoff_json("\\\\.\\pipe\\kicad \"api\"", "t\nk\u{1}", 42);
        assert_eq!(
            s,
            "{\"socket\":\"\\\\\\\\.\\\\pipe\\\\kicad \\\"api\\\"\",\"token\":\"t\\nk\\u0001\",\"written_at_ms\":42}"
        );
    }

    #[cfg(unix)]
    #[test]
    fn handoff_file_is_owner_only() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir().join(format!("cek-own-{}", std::process::id()));
        let dir = base.join("new");
        let p = write_handoff(&dir, "ipc:///tmp/a", "tok", 7).unwrap();
        let m = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(m(&p), 0o600);
        assert_eq!(m(&dir), 0o700);
        assert!(std::fs::read_to_string(&p).unwrap().contains("\"token\":\"tok\""));
        // never overwrites an existing file
        let again = write_handoff(&dir, "x", "y", 7);
        assert!(again.is_err());
        assert!(std::fs::read_to_string(&p).unwrap().contains("ipc:///tmp/a"));
        // a group/other-accessible folder is refused
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        let e = write_handoff(&dir, "x", "secret-token", 8).unwrap_err();
        assert!(e.contains("is not private") && !e.contains("secret-token"), "{e}");
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn app_command_has_two_args_and_no_token_env() {
        let l = Launch { app: PathBuf::from("/a b/app"), handoff_dir: PathBuf::from("/h"), app_id: None };
        let c = app_command(&l, Path::new("/h/kicad-1-2.json"));
        let args: Vec<_> = c.get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(args, ["--kicad-handoff", "/h/kicad-1-2.json"]);
        let removed: Vec<_> = c.get_envs().filter(|(_, v)| v.is_none()).map(|(k, _)| k.to_string_lossy().into_owned()).collect();
        assert!(removed.contains(&"KICAD_API_TOKEN".to_string()) && removed.contains(&"KICAD_API_SOCKET".to_string()));
    }

    #[cfg(windows)]
    #[test]
    fn the_app_does_not_start_in_the_plugin_folder() {
        let l = Launch { app: PathBuf::from("C:\\Apps\\CopperEM\\CopperEM.exe"), handoff_dir: PathBuf::from("C:\\h"), app_id: None };
        let c = app_command(&l, Path::new("C:\\h\\kicad-1-2.json"));
        assert_eq!(c.get_current_dir(), Some(Path::new("C:\\Apps\\CopperEM")));
    }

    #[test]
    fn launch_json_app_id_is_optional_and_a_plain_name() {
        let app = json_escape(&exe());
        let h = json_escape(&abs("h").to_string_lossy());
        let l = parse_launch_json(&format!("{{\"app\": \"{app}\", \"handoff_dir\": \"{h}\", \"app_id\": \"dev.copperem.app\"}}")).unwrap();
        assert_eq!(l.app_id.as_deref(), Some("dev.copperem.app"));
        let l = parse_launch_json(&format!("{{\"app\": \"{app}\", \"handoff_dir\": \"{h}\"}}")).unwrap();
        assert_eq!(l.app_id, None, "an older launch.json has none");
        for bad in ["", "..", ".", "a/b", "a\\\\b"] {
            let e = parse_launch_json(&format!("{{\"app\": \"{app}\", \"handoff_dir\": \"{h}\", \"app_id\": \"{bad}\"}}")).unwrap_err();
            assert!(e.contains("app_id"), "{bad}: {e}");
        }
    }

    #[test]
    fn handoff_dir_is_the_runtime_dir_on_unix_when_set() {
        // the rule itself, on any host: the paths are absolute for the platform the test runs on
        let l = Launch {
            app: abs("opt/CopperEM/copperem"),
            handoff_dir: abs("home/u/.local/share/dev.copperem.app/kicad-handoff"),
            app_id: Some("dev.copperem.app".into()),
        };
        let rt = abs("run/user/1000");
        let xdg = |v: String| move |k: &str| (k == "XDG_RUNTIME_DIR").then(|| v.clone());
        let rt_env = || xdg(rt.to_string_lossy().into_owned());
        assert_eq!(handoff_dir(&l, &rt_env(), true), rt.join("dev.copperem.app").join("kicad-handoff"));
        // as the app decides it (kicad.rs handoff_dir_for): launch.json's folder on Windows, without the variable or with a
        // relative one, and for an older launch.json without app_id
        assert_eq!(handoff_dir(&l, &rt_env(), false), l.handoff_dir);
        assert_eq!(handoff_dir(&l, &|_: &str| None, true), l.handoff_dir);
        assert_eq!(handoff_dir(&l, &xdg(String::new()), true), l.handoff_dir);
        assert_eq!(handoff_dir(&l, &xdg("run/user/1000".into()), true), l.handoff_dir);
        let old = Launch { app_id: None, ..l.clone() };
        assert_eq!(handoff_dir(&old, &rt_env(), true), old.handoff_dir);
    }
}
