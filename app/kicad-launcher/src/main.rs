use copperem_kicad::{app_command, handoff_dir, parse_launch_json, write_handoff, SPAWN_ERR_PREFIX};
use std::process::exit;

fn fail(msg: &str) -> ! {
    eprintln!("CopperEM launcher: {msg}");
    exit(2)
}

fn now_ms() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}

fn run() -> Result<(), String> {
    // The token is only ever held in these locals; nothing below prints them.
    let socket = std::env::var("KICAD_API_SOCKET")
        .map_err(|_| "not started by KiCad (KICAD_API_SOCKET is not set)".to_string())?;
    let token = std::env::var("KICAD_API_TOKEN").unwrap_or_default();
    let exe = std::env::current_exe().map_err(|e| format!("cannot find its own path: {e}"))?;
    let dir = exe.parent().ok_or("cannot find its own folder")?;
    let launch_path = dir.join("launch.json");
    let text = std::fs::read_to_string(&launch_path)
        .map_err(|e| format!("cannot read {}: {e}", launch_path.display()))?;
    let launch = parse_launch_json(&text).map_err(|e| format!("{}: {e}", launch_path.display()))?;
    let folder = handoff_dir(&launch, &|k| std::env::var(k).ok(), cfg!(unix));
    let handoff = write_handoff(&folder, &socket, &token, now_ms())?;
    let spawned = spawn_app(&launch, &handoff);
    if spawned.is_err() {
        let _ = std::fs::remove_file(&handoff); // the token must not outlive a failed launch
    }
    spawned
}

fn spawn_app(launch: &copperem_kicad::Launch, handoff: &std::path::Path) -> Result<(), String> {
    copperem_kicad::keep_std_handles_from_children();
    let mut cmd = app_command(launch, handoff);
    let first = cmd.spawn();
    #[cfg(windows)]
    let first = match first {
        // Some job objects forbid breaking away: retry without it.
        Err(_) => copperem_kicad::app_command_with(launch, handoff, false).spawn(),
        ok => ok,
    };
    first.map_err(|e| format!("{SPAWN_ERR_PREFIX} {}: {e}", launch.app.display()))?;
    Ok(())
}

fn main() {
    // A panic message must never carry the environment: print a fixed line.
    std::panic::set_hook(Box::new(|_| {
        eprintln!("CopperEM launcher: internal error");
    }));
    match run() {
        Ok(()) => exit(0),
        Err(e) => fail(&e),
    }
}
