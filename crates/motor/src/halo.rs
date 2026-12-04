//! Halo tracking: while a halo target is attached, poll its window rect every 50 ms and emit `halo.geometry`
//! (and `ax.window_moved`) whenever the rect or dpi changes. A simple poller; UIA/AX move events can replace it.

use crate::mutex::Emitter;
use crate::proto::WindowRef;
use serde_json::json;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

pub const POLL: Duration = Duration::from_millis(50);

#[derive(Default)]
pub struct Halo {
    generation: Arc<AtomicU64>,
}

impl Halo {
    pub fn attach(&self, target: WindowRef, emit: Emitter) -> serde_json::Value {
        let gen = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let current = self.generation.clone();
        let first = crate::winfo::info(&target);
        std::thread::Builder::new()
            .name("halo-poll".into())
            .spawn(move || {
                let mut last = None;
                while current.load(Ordering::SeqCst) == gen {
                    match crate::winfo::info(&target) {
                        Some(i) => {
                            let key = (i.rect, i.dpi);
                            if last != Some(key) {
                                emit("halo.geometry", json!({"window": i.window, "rect": i.rect, "dpi": i.dpi.clamp(0.5, 8.0)}));
                                if last.is_some() {
                                    emit("ax.window_moved", json!({"window": i.window, "rect": i.rect}));
                                }
                                last = Some(key);
                            }
                        }
                        None => {
                            emit("sys.log", json!({"level": "info", "msg": "halo target window is gone"}));
                            break;
                        }
                    }
                    std::thread::sleep(POLL);
                }
            })
            .ok();
        json!({"ok": true, "found": first.is_some(), "rect": first.map(|i| i.rect)})
    }

    pub fn detach(&self) -> serde_json::Value {
        self.generation.fetch_add(1, Ordering::SeqCst);
        json!({"ok": true})
    }
}
