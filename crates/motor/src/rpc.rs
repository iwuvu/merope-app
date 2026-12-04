//! JSON-RPC 2.0 transport. Framing: u32 little-endian length prefix + UTF-8 JSON (named pipe / Unix socket), or
//! newline-delimited JSON (`--stdio`, for tests). One writer task per connection; requests that can block
//! (motion, AX, capture) run on the blocking pool so Esc/preemption and pings stay responsive.
//!
//! Endpoints: Windows `\\.\pipe\merope-motor-<user>` (DACL: SYSTEM + the current user only, remote clients
//! rejected); Unix `$TMPDIR/merope-motor.sock` (mode 0600). Plus the token check in sys.hello.

use crate::dispatch::{Daemon, Session};
use crate::proto::{codes, Incoming, RpcError};
use serde_json::{json, Value};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader};
use tokio::sync::mpsc;

pub const MAX_FRAME: usize = 64 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Framing {
    LengthPrefixed,
    Lines,
}

pub fn encode(framing: Framing, msg: &str) -> Vec<u8> {
    match framing {
        Framing::LengthPrefixed => {
            let mut v = (msg.len() as u32).to_le_bytes().to_vec();
            v.extend_from_slice(msg.as_bytes());
            v
        }
        Framing::Lines => {
            let mut v = msg.as_bytes().to_vec();
            v.push(b'\n');
            v
        }
    }
}

async fn read_frame<R: AsyncRead + Unpin>(r: &mut BufReader<R>, framing: Framing) -> std::io::Result<Option<Vec<u8>>> {
    match framing {
        Framing::LengthPrefixed => {
            let mut len = [0u8; 4];
            match r.read_exact(&mut len).await {
                Ok(_) => {}
                Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(None),
                Err(e) => return Err(e),
            }
            let n = u32::from_le_bytes(len) as usize;
            if n > MAX_FRAME {
                return Err(std::io::Error::new(std::io::ErrorKind::InvalidData, "frame too large"));
            }
            let mut buf = vec![0u8; n];
            r.read_exact(&mut buf).await?;
            Ok(Some(buf))
        }
        Framing::Lines => loop {
            let mut line = String::new();
            if r.read_line(&mut line).await? == 0 {
                return Ok(None);
            }
            if !line.trim().is_empty() {
                return Ok(Some(line.into_bytes()));
            }
        },
    }
}

fn response(id: Value, result: Result<Value, RpcError>) -> String {
    match result {
        Ok(v) => json!({"jsonrpc": "2.0", "id": id, "result": v}),
        Err(e) => json!({"jsonrpc": "2.0", "id": id, "error": e}),
    }
    .to_string()
}

/// Methods answered inline on the reader (cheap, and ordering matters for sys.hello).
fn inline(method: &str) -> bool {
    matches!(method, "sys.hello" | "sys.ping" | "sys.shutdown" | "mutex.acquire" | "mutex.release" | "halo.attach" | "halo.detach")
}

pub async fn serve_conn<R, W>(daemon: Arc<Daemon>, reader: R, mut writer: W, framing: Framing)
where
    R: AsyncRead + Unpin + Send + 'static,
    W: AsyncWrite + Unpin + Send + 'static,
{
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    let writer_task = tokio::spawn(async move {
        while let Some(msg) = rx.recv().await {
            if writer.write_all(&encode(framing, &msg)).await.is_err() || writer.flush().await.is_err() {
                break;
            }
        }
    });
    let sess = Arc::new(Session::new(Some(tx.clone())));
    let mut reader = BufReader::new(reader);
    let mut pending = vec![];
    loop {
        let frame = match read_frame(&mut reader, framing).await {
            Ok(Some(f)) => f,
            Ok(None) => break,
            Err(e) => {
                let _ = tx.send(response(Value::Null, Err(RpcError::new(codes::PARSE_ERROR, e.to_string()))));
                break;
            }
        };
        let msg: Incoming = match serde_json::from_slice(&frame) {
            Ok(m) => m,
            Err(e) => {
                let _ = tx.send(response(Value::Null, Err(RpcError::new(codes::PARSE_ERROR, format!("parse error: {e}")))));
                continue;
            }
        };
        let (Some(method), Some("2.0")) = (msg.method.clone(), msg.jsonrpc.as_deref()) else {
            let id = msg.id.clone().unwrap_or(Value::Null);
            let _ = tx.send(response(id, Err(RpcError::new(codes::INVALID_REQUEST, "not a JSON-RPC 2.0 request"))));
            continue;
        };
        let Some(id) = msg.id.clone() else {
            continue; // notifications to Motor carry nothing it acts on
        };
        if inline(&method) {
            let r = daemon.handle(&sess, &method, msg.params);
            let _ = tx.send(response(id, r));
        } else {
            let (d, s, tx2) = (daemon.clone(), sess.clone(), tx.clone());
            pending.push(tokio::task::spawn_blocking(move || {
                let r = d.handle(&s, &method, msg.params);
                let _ = tx2.send(response(id, r));
            }));
            pending.retain(|h| !h.is_finished());
        }
    }
    // let in-flight requests answer, then stop the writer
    for h in pending {
        let _ = h.await;
    }
    drop(tx);
    drop(sess);
    writer_task.abort();
}

pub async fn serve_stdio(daemon: Arc<Daemon>) {
    serve_conn(daemon, tokio::io::stdin(), tokio::io::stdout(), Framing::Lines).await;
}

/// `merope-motor-<user>` with anything unusual in the user name replaced.
pub fn endpoint_suffix() -> String {
    let user = std::env::var("USERNAME").or_else(|_| std::env::var("USER")).unwrap_or_else(|_| "user".into());
    user.chars().map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' }).collect()
}

#[cfg(windows)]
pub fn default_endpoint() -> String {
    format!(r"\\.\pipe\merope-motor-{}", endpoint_suffix())
}

#[cfg(unix)]
pub fn default_endpoint() -> String {
    std::env::temp_dir().join("merope-motor.sock").to_string_lossy().into_owned()
}

#[cfg(windows)]
pub async fn serve_endpoint(daemon: Arc<Daemon>, name: &str) -> std::io::Result<()> {
    use tokio::net::windows::named_pipe::ServerOptions;
    use windows::core::PCWSTR;
    use windows::Win32::Security::Authorization::{ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1};
    use windows::Win32::Security::{PSECURITY_DESCRIPTOR, SECURITY_ATTRIBUTES};

    // SYSTEM + the current user, nobody else (the default pipe DACL lets Everyone read).
    let sid = crate::preflight::win::user_sid().ok_or_else(|| std::io::Error::other("cannot read the user SID"))?;
    let sddl: Vec<u16> = format!("D:P(A;;GA;;;SY)(A;;GA;;;{sid})").encode_utf16().chain([0]).collect();
    let mut psd = PSECURITY_DESCRIPTOR::default();
    unsafe { ConvertStringSecurityDescriptorToSecurityDescriptorW(PCWSTR(sddl.as_ptr()), SDDL_REVISION_1, &mut psd, None) }
        .map_err(|e| std::io::Error::other(format!("pipe security descriptor: {e}")))?;
    // psd lives for the whole process (one per daemon), so it is never freed.
    let mut sa = SECURITY_ATTRIBUTES {
        nLength: std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: psd.0,
        bInheritHandle: false.into(),
    };
    let sa_ptr = &mut sa as *mut SECURITY_ATTRIBUTES as *mut std::ffi::c_void;
    let create = |first: bool| unsafe {
        ServerOptions::new().first_pipe_instance(first).reject_remote_clients(true).create_with_security_attributes_raw(name, sa_ptr)
    };
    let mut server = create(true)?;
    eprintln!("merope-motor listening on {name}");
    loop {
        server.connect().await?;
        let conn = server;
        server = create(false)?;
        let d = daemon.clone();
        tokio::spawn(async move {
            let (r, w) = tokio::io::split(conn);
            serve_conn(d, r, w, Framing::LengthPrefixed).await;
        });
    }
}

#[cfg(unix)]
pub async fn serve_endpoint(daemon: Arc<Daemon>, path: &str) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    use tokio::net::UnixListener;
    let _ = std::fs::remove_file(path);
    // owner-only right after bind; the sys.hello token check covers the moment in between
    let listener = UnixListener::bind(path)?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    eprintln!("merope-motor listening on {path}");
    loop {
        let (stream, _) = listener.accept().await?;
        let d = daemon.clone();
        tokio::spawn(async move {
            let (r, w) = stream.into_split();
            serve_conn(d, r, w, Framing::LengthPrefixed).await;
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn framing() {
        assert_eq!(encode(Framing::LengthPrefixed, "{}"), vec![2, 0, 0, 0, b'{', b'}']);
        assert_eq!(encode(Framing::Lines, "{}"), b"{}\n".to_vec());
    }

    #[tokio::test]
    async fn length_prefixed_roundtrip_over_duplex() {
        let daemon = Daemon::new(None);
        let (client, server) = tokio::io::duplex(1 << 16);
        let (sr, sw) = tokio::io::split(server);
        tokio::spawn(serve_conn(daemon, sr, sw, Framing::LengthPrefixed));
        let (mut cr, mut cw) = tokio::io::split(client);
        let req = json!({"jsonrpc": "2.0", "id": 1, "method": "sys.hello", "params": {"protocol_version": "1.0.0", "role": "orchestrator"},
            "meta": {"trace_id": "trace-0001", "ts": 0.0}})
        .to_string();
        cw.write_all(&encode(Framing::LengthPrefixed, &req)).await.unwrap();
        let mut len = [0u8; 4];
        cr.read_exact(&mut len).await.unwrap();
        let mut buf = vec![0u8; u32::from_le_bytes(len) as usize];
        cr.read_exact(&mut buf).await.unwrap();
        let v: Value = serde_json::from_slice(&buf).unwrap();
        assert_eq!(v["id"], 1);
        assert_eq!(v["result"]["role"], "motor");
        // garbage → parse error with id null
        cw.write_all(&encode(Framing::LengthPrefixed, "not json")).await.unwrap();
        cr.read_exact(&mut len).await.unwrap();
        let mut buf = vec![0u8; u32::from_le_bytes(len) as usize];
        cr.read_exact(&mut buf).await.unwrap();
        let v: Value = serde_json::from_slice(&buf).unwrap();
        assert_eq!(v["error"]["code"], codes::PARSE_ERROR);
        assert!(v["id"].is_null());
    }
}
