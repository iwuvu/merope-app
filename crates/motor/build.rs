//! Embeds the Windows application manifest (PerMonitorV2 DPI awareness, asInvoker) into merope-motor.exe.
fn main() {
    println!("cargo:rerun-if-changed=assets/merope-motor.manifest");
    println!("cargo:rerun-if-changed=assets/merope-motor.rc");
    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os == "windows" {
        // The manifest only goes into the binary; test harness executables are left alone.
        embed_resource::compile_for("assets/merope-motor.rc", ["merope-motor"], embed_resource::NONE)
            .manifest_required()
            .expect("embedding the Windows manifest failed");
    }
}
