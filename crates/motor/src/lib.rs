//! Merope Motor Daemon: input synthesis with biomimetic kinematics, the Input Control Mutex with low-level
//! hooks, accessibility (UIA / AX), screen capture with ROI diff, preflight and the demonstration recorder,
//! served over JSON-RPC 2.0 (see `protocol/merope-rpc.schema.json` and `proto.rs`).

pub mod ax;
pub mod dispatch;
pub mod halo;
pub mod hooks;
pub mod input;
pub mod kinematics;
pub mod mutex;
pub mod preflight;
pub mod proto;
pub mod recorder;
pub mod rpc;
pub mod screen;
pub mod synth;
pub mod winfo;
