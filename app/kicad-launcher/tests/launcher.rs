use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// Held while a test copies an executable and while it starts a process. Tests run on parallel threads: a process forked
/// by one thread holds, until it execs, every fd the test process has open, including another thread's half-written copy
/// of a binary, and executing that copy then fails with ETXTBSY ("Text file busy"). With copies and forks serialised, no
/// fork sees a write handle. spawn() returns only after the child's exec, so the lock is not held while it runs.
static EXEC: Mutex<()> = Mutex::new(());

fn copy_exe(from: &str, to: &Path) {
    let _g = EXEC.lock().unwrap_or_else(|e| e.into_inner());
    std::fs::copy(from, to).unwrap();
}

/// `cmd.output()`, with the fork under EXEC.
fn run_exe(cmd: &mut Command) -> Output {
    let child = {
        let _g = EXEC.lock().unwrap_or_else(|e| e.into_inner());
        cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap()
    };
    child.wait_with_output().unwrap()
}

const BIN: &str = env!("CARGO_BIN_EXE_copperem-kicad");

fn esc(p: &Path) -> String {
    p.to_string_lossy().replace('\\', "\\\\").replace('"', "\\\"")
}

fn temp(name: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("cek-{name}-{}", std::process::id())).join("path with spaces \u{e9}");
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn install(dir: &Path) -> PathBuf {
    let exe = dir.join(if cfg!(windows) { "copperem-kicad.exe" } else { "copperem-kicad" });
    copy_exe(BIN, &exe);
    exe
}

fn wait_for(p: &Path) {
    let t = Instant::now();
    while !p.exists() {
        assert!(t.elapsed() < Duration::from_secs(10), "timeout waiting for {}", p.display());
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn missing_socket_env_exits_2_with_message() {
    let dir = temp("nosock");
    let exe = install(&dir);
    let out = run_exe(Command::new(&exe).env_remove("KICAD_API_SOCKET").env("KICAD_API_TOKEN", "sekrit"));
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(
        String::from_utf8_lossy(&out.stderr),
        "CopperEM launcher: not started by KiCad (KICAD_API_SOCKET is not set)\n"
    );
    assert!(out.stdout.is_empty());
}

#[test]
fn bad_launch_json_exits_2_without_token() {
    let dir = temp("badjson");
    let exe = install(&dir);
    std::fs::write(dir.join("launch.json"), "{\"app\": \"rel\", \"handoff_dir\": \"/x\"}").unwrap();
    let out = run_exe(Command::new(&exe).env("KICAD_API_SOCKET", "ipc:///tmp/s").env("KICAD_API_TOKEN", "sekrit"));
    assert_eq!(out.status.code(), Some(2));
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(err.starts_with("CopperEM launcher: ") && err.lines().count() == 1 && !err.contains("sekrit"), "{err}");
}

const RECORDER: &str = env!("CARGO_BIN_EXE_argv-recorder");

#[test]
fn launches_app_path_with_spaces() {
    let dir = temp("e2e");
    let exe = install(&dir);
    let app = dir.join(if cfg!(windows) { "stub app.exe" } else { "stub app" });
    copy_exe(RECORDER, &app);
    let argv = dir.join("argv.txt");
    let envf = dir.join("env.txt");
    let done = dir.join("done.txt");
    let hd = dir.join("hand off");
    std::fs::write(dir.join("launch.json"), format!("{{\"app\": \"{}\", \"handoff_dir\": \"{}\", \"future\": [1]}}", esc(&app), esc(&hd))).unwrap();

    let out = run_exe(
        Command::new(&exe)
            .current_dir(&dir)
            .env("KICAD_API_SOCKET", if cfg!(windows) { "\\\\.\\pipe\\kicad\\api" } else { "ipc:///tmp/kicad/api.sock" })
            .env("KICAD_API_TOKEN", "tok-\"abc\"")
    );
    assert_eq!(out.status.code(), Some(0), "{}", String::from_utf8_lossy(&out.stderr));
    assert!(out.stdout.is_empty() && out.stderr.is_empty());
    // the launcher returned while the stub is still sleeping
    assert!(!done.exists(), "launcher waited for the app");

    wait_for(&argv);
    let files: Vec<_> = std::fs::read_dir(&hd).unwrap().map(|e| e.unwrap().path()).collect();
    assert_eq!(files.len(), 1);
    let h = std::fs::read_to_string(&files[0]).unwrap();
    if cfg!(windows) {
        assert!(h.contains("\"socket\":\"\\\\\\\\.\\\\pipe\\\\kicad\\\\api\""), "{h}");
    } else {
        assert!(h.contains("\"socket\":\"ipc:///tmp/kicad/api.sock\""), "{h}");
    }
    assert!(h.contains("\"token\":\"tok-\\\"abc\\\"\""), "{h}");
    assert!(h.contains("\"written_at_ms\":"));
    assert_eq!(std::fs::read_to_string(&argv).unwrap(), format!("--kicad-handoff\n{}\n", files[0].display()));
    let env = std::fs::read_to_string(&envf).unwrap();
    assert_eq!(env, "KICAD_API_TOKEN=absent\nKICAD_API_SOCKET=absent\n", "KiCad variables leaked into the child environment");
    wait_for(&done);
    let _ = std::fs::remove_dir_all(dir.parent().unwrap());
}

#[cfg(unix)]
#[test]
fn failed_spawn_removes_the_handoff_file() {
    let dir = temp("spawnfail");
    let exe = install(&dir);
    let app = dir.join("not executable");
    std::fs::write(&app, "#!/bin/sh\n").unwrap(); // mode 0644: exec fails with EACCES
    let hd = dir.join("hand off");
    std::fs::write(dir.join("launch.json"), format!("{{\"app\": \"{}\", \"handoff_dir\": \"{}\"}}", esc(&app), esc(&hd))).unwrap();
    let out = run_exe(
        Command::new(&exe)
            .current_dir(&dir)
            .env("KICAD_API_SOCKET", "ipc:///tmp/s")
            .env("KICAD_API_TOKEN", "sekrit")
    );
    assert_eq!(out.status.code(), Some(2));
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(err.starts_with("CopperEM launcher: ") && !err.contains("sekrit"), "{err}");
    let left: Vec<_> = std::fs::read_dir(&hd).unwrap().map(|e| e.unwrap().path()).collect();
    assert!(left.is_empty(), "hand-off file survived a failed launch: {left:?}");
    let _ = std::fs::remove_dir_all(dir.parent().unwrap());
}

#[cfg(unix)]
#[test]
fn handoff_goes_to_the_runtime_dir_when_launch_json_names_the_app_id() {
    use std::os::unix::fs::PermissionsExt;
    let dir = temp("xdg");
    let exe = install(&dir);
    let app = dir.join("stub app");
    copy_exe(RECORDER, &app);
    let argv = dir.join("argv.txt");
    let local = dir.join("local data");
    let run = dir.join("run user");
    std::fs::create_dir_all(&run).unwrap();
    std::fs::write(
        dir.join("launch.json"),
        format!("{{\"app\": \"{}\", \"handoff_dir\": \"{}\", \"app_id\": \"dev.copperem.app\"}}", esc(&app), esc(&local)),
    )
    .unwrap();
    let out = run_exe(
        Command::new(&exe)
            .current_dir(&dir)
            .env("XDG_RUNTIME_DIR", &run)
            .env("KICAD_API_SOCKET", "ipc:///tmp/s")
            .env("KICAD_API_TOKEN", "sekrit")
    );
    assert_eq!(out.status.code(), Some(0), "{}", String::from_utf8_lossy(&out.stderr));
    wait_for(&argv);
    let hd = run.join("dev.copperem.app").join("kicad-handoff");
    let files: Vec<_> = std::fs::read_dir(&hd).unwrap().map(|e| e.unwrap().path()).collect();
    assert_eq!(files.len(), 1, "{files:?}");
    assert!(!local.exists(), "the hand-off went to the local data folder, not the runtime dir");
    assert_eq!(std::fs::metadata(&hd).unwrap().permissions().mode() & 0o777, 0o700);
    assert_eq!(std::fs::metadata(&files[0]).unwrap().permissions().mode() & 0o777, 0o600);
    assert_eq!(std::fs::read_to_string(&argv).unwrap(), format!("--kicad-handoff\n{}\n", files[0].display()));
    wait_for(&dir.join("done.txt"));
    let _ = std::fs::remove_dir_all(dir.parent().unwrap());
}
