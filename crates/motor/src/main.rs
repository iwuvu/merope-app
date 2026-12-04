//! merope-motor
//!
//!   merope-motor                      serve on the named pipe / Unix socket (default endpoint)
//!   merope-motor --endpoint NAME      serve on another pipe name / socket path
//!   merope-motor --stdio              newline-delimited JSON-RPC on stdin/stdout (tests)
//!   merope-motor preflight [--json]   permission / environment checks
//!   merope-motor dry-run move --from x,y --to x,y [--seed N] [--profile human|fast]
//!                                     print the planned cursor path and its bounding box (no input)
//!
//! Env: MEROPE_RPC_TOKEN (required in sys.hello when set), MEROPE_MOTOR_SEED (pin the motion seed).

use merope_motor::{dispatch::Daemon, preflight, proto, rpc, synth};
use serde_json::json;
use std::process::ExitCode;

fn usage() -> ExitCode {
    eprintln!(
        "usage: merope-motor [--stdio | --endpoint NAME]\n       merope-motor preflight [--json]\n       merope-motor dry-run move --from x,y --to x,y [--seed N] [--profile human|fast]"
    );
    ExitCode::from(2)
}

fn point(s: &str) -> Option<proto::Point> {
    let (x, y) = s.split_once(',')?;
    Some(proto::Point::new(x.trim().parse().ok()?, y.trim().parse().ok()?))
}

fn flag<'a>(args: &'a [String], name: &str) -> Option<&'a str> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).map(|s| s.as_str())
}

fn dry_run(args: &[String]) -> ExitCode {
    if args.first().map(|s| s.as_str()) != Some("move") {
        return usage();
    }
    let (Some(from), Some(to)) = (flag(args, "--from").and_then(point), flag(args, "--to").and_then(point)) else {
        return usage();
    };
    let seed = flag(args, "--seed").and_then(|s| s.parse().ok()).unwrap_or(0);
    let profile = match flag(args, "--profile") {
        Some("fast") => proto::Profile::Fast,
        _ => proto::Profile::Human,
    };
    let (plan, preview) = synth::preview_move(from, to, profile, seed);
    let out = json!({
        "bbox_preview": preview.bbox_preview,
        "path": preview.path,
        "t_ms": plan.points.iter().map(|p| (p.t_ms * 10.0).round() / 10.0).collect::<Vec<_>>(),
        "duration_ms": plan.duration_ms,
        "overshoot": plan.overshoot,
        "seed": seed,
    });
    println!("{out}");
    ExitCode::SUCCESS
}

fn run_preflight(args: &[String]) -> ExitCode {
    let checks = preflight::run();
    if args.iter().any(|a| a == "--json") {
        println!("{}", serde_json::to_string_pretty(&checks).unwrap_or_default());
    } else {
        for c in &checks {
            println!("[{}] {}{}", if c.ok { " ok " } else { "FAIL" }, c.check, c.fix_hint.as_ref().map(|h| format!(" - {h}")).unwrap_or_default());
        }
    }
    if checks.iter().all(|c| c.ok) {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

fn main() -> ExitCode {
    preflight::init_dpi_awareness();
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(|s| s.as_str()) {
        Some("preflight") => return run_preflight(&args[1..]),
        Some("dry-run") => return dry_run(&args[1..]),
        Some("--version") => {
            println!("merope-motor {} (protocol {})", env!("CARGO_PKG_VERSION"), proto::PROTOCOL_VERSION);
            return ExitCode::SUCCESS;
        }
        Some("-h" | "--help") => {
            let _ = usage();
            return ExitCode::SUCCESS;
        }
        _ => {}
    }
    let rt = match tokio::runtime::Builder::new_multi_thread().enable_all().build() {
        Ok(rt) => rt,
        Err(e) => {
            eprintln!("tokio: {e}");
            return ExitCode::from(1);
        }
    };
    let daemon = Daemon::new(std::env::var("MEROPE_RPC_TOKEN").ok());
    if args.iter().any(|a| a == "--stdio") {
        rt.block_on(rpc::serve_stdio(daemon));
        merope_motor::hooks::stop();
        return ExitCode::SUCCESS;
    }
    let endpoint = flag(&args, "--endpoint").map(String::from).unwrap_or_else(rpc::default_endpoint);
    match rt.block_on(rpc::serve_endpoint(daemon, &endpoint)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("merope-motor: {e}");
            ExitCode::from(1)
        }
    }
}
