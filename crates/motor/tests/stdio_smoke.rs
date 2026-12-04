//! Integration smoke: run `merope-motor --stdio`, speak newline-delimited JSON-RPC to it. Dry-run only: nothing
//! here injects input (the real motor call is expected to fail at the mutex check).

use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn req(id: u64, method: &str, params: Value) -> String {
    json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params,
           "meta": {"trace_id": format!("smoke-{id:04}"), "ts": 0.0}})
    .to_string()
}

#[test]
fn stdio_smoke() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_merope-motor"))
        .arg("--stdio")
        .env_remove("MEROPE_RPC_TOKEN")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("spawn merope-motor");
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let (tx, rx) = std::sync::mpsc::channel::<Value>();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            let Ok(line) = line else { break };
            if let Ok(v) = serde_json::from_str::<Value>(&line) {
                let _ = tx.send(v);
            }
        }
    });

    let requests = [
        req(1, "sys.hello", json!({"protocol_version": "1.0.0", "role": "orchestrator"})),
        req(2, "motor.move", json!({"to": {"x": 640, "y": 360}, "dry_run": true})),
        req(3, "motor.click", json!({"at": {"x": 100, "y": 120}, "button": "right", "dry_run": true})),
        req(4, "preflight.run", json!({})),
        req(5, "motor.move", json!({"to": {"x": 1, "y": 1}})),
        req(6, "no.such_method", json!({})),
        req(7, "sys.ping", json!({})),
    ];
    for r in &requests {
        writeln!(stdin, "{r}").unwrap();
    }
    stdin.flush().unwrap();

    let mut got: HashMap<u64, Value> = HashMap::new();
    let deadline = Instant::now() + Duration::from_secs(60);
    while got.len() < requests.len() && Instant::now() < deadline {
        if let Ok(v) = rx.recv_timeout(Duration::from_millis(500)) {
            if let Some(id) = v["id"].as_u64() {
                got.insert(id, v);
            }
        }
    }
    drop(stdin); // EOF: the daemon exits
    let status = child.wait_timeout_or_kill(Duration::from_secs(10));
    assert_eq!(got.len(), requests.len(), "responses: {got:?}");

    let hello = &got[&1]["result"];
    assert_eq!(hello["role"], "motor");
    assert_eq!(hello["protocol_version"], "1.0.0");

    let mv = &got[&2]["result"];
    let path = mv["path"].as_array().expect("path");
    assert!(path.len() >= 2);
    assert_eq!(path.last().unwrap(), &json!({"x": 640.0, "y": 360.0}));
    for k in ["x", "y", "w", "h"] {
        assert!(mv["bbox_preview"][k].is_number(), "bbox_preview.{k}");
    }

    let click = &got[&3]["result"];
    assert_eq!(click["bbox_preview"], json!({"x": 88.0, "y": 108.0, "w": 24.0, "h": 24.0}));
    assert_eq!(click["path"].as_array().unwrap().last().unwrap(), &json!({"x": 100.0, "y": 120.0}));

    let checks = got[&4]["result"].as_array().expect("preflight list");
    assert!(!checks.is_empty());
    for c in checks {
        assert!(c["check"].is_string() && c["ok"].is_boolean());
        assert!(c.get("fix_hint").is_some() && c.get("deeplink").is_some());
    }

    assert_eq!(got[&5]["error"]["code"], -32010, "real motion without the mutex must be refused");
    assert_eq!(got[&6]["error"]["code"], -32601);
    assert_eq!(got[&7]["result"]["pong"], true);
    assert!(status, "daemon exits on stdin EOF");
}

trait WaitTimeout {
    fn wait_timeout_or_kill(&mut self, t: Duration) -> bool;
}

impl WaitTimeout for std::process::Child {
    fn wait_timeout_or_kill(&mut self, t: Duration) -> bool {
        let end = Instant::now() + t;
        while Instant::now() < end {
            if let Ok(Some(_)) = self.try_wait() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let _ = self.kill();
        false
    }
}
