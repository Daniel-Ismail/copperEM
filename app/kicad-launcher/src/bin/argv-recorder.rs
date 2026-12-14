// Test-only stub app (never shipped; build-launcher.mjs copies only copperem-kicad).
// Records its argv and whether KiCad's variables are present in its environment, next to its own exe:
// argv.txt (one argument per line, written atomically), env.txt, then done.txt after ~1 s.
use std::fs;

fn main() {
    let exe = std::env::current_exe().expect("exe");
    let dir = exe.parent().expect("dir");
    let argv: String = std::env::args_os().skip(1).map(|a| format!("{}\n", a.to_string_lossy())).collect();
    let env = ["KICAD_API_TOKEN", "KICAD_API_SOCKET"]
        .iter()
        .map(|k| format!("{k}={}\n", if std::env::var_os(k).is_some() { "present" } else { "absent" }))
        .collect::<String>();
    fs::write(dir.join("env.txt"), env).expect("env");
    fs::write(dir.join("argv.txt.tmp"), argv).expect("argv tmp");
    fs::rename(dir.join("argv.txt.tmp"), dir.join("argv.txt")).expect("argv");
    std::thread::sleep(std::time::Duration::from_secs(1));
    fs::write(dir.join("done.txt"), "x\n").expect("done");
}
