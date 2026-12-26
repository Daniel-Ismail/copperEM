fn main() {
    // Tauri wants every resource folder to exist, also for `cargo test` and development, which do without openEMS. The release
    // check (app/scripts/dev-sidecar.mjs) refuses installers without the real one (tools/openems/bundle).
    let openems = std::path::Path::new("binaries/openems");
    if !openems.exists() {
        std::fs::create_dir_all(openems).expect("cannot make binaries/openems");
        std::fs::write(openems.join("README.txt"), "openEMS is not in this development build.\n").expect("cannot write binaries/openems/README.txt");
    }
    tauri_build::build()
}
