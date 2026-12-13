//! Oni desktop shell. Owns the backend lifecycle: starts `oni-server` and `oni-tools` if nothing is
//! already listening on their ports, opens the window on the dashboard the backend serves
//! (`npm run build:served`), and stops only the processes IT started when the app quits.
//! Stage (the computer-use service) is separate and is not started here.

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

const SERVER_PORT: u16 = 8765;
const TOOLS_PORT: u16 = 8770;

struct Managed(Mutex<Vec<Child>>);

fn listening(port: u16) -> bool {
    let addr: SocketAddr = ([127, 0, 0, 1], port).into();
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

/// The repo root: `ONI_HOME` if set, else two levels above this crate (dashboard/src-tauri).
fn project_root() -> PathBuf {
    std::env::var_os("ONI_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join(".."))
}

fn spawn(bin: &str, root: &PathBuf) -> Option<Child> {
    let exe = root.join(".venv").join("bin").join(bin);
    Command::new(exe)
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .ok()
}

fn wait_for(port: u16, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if listening(port) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    false
}

pub fn run() {
    let app = tauri::Builder::default()
        .manage(Managed(Mutex::new(Vec::new())))
        .setup(|app| {
            let root = project_root();
            let managed = app.state::<Managed>();
            // Tools first: the backend's engine connects to them when a turn starts.
            for (bin, port) in [("oni-tools", TOOLS_PORT), ("oni-server", SERVER_PORT)] {
                if !listening(port) {
                    if let Some(child) = spawn(bin, &root) {
                        managed.0.lock().unwrap().push(child);
                    }
                }
            }
            let url = if wait_for(SERVER_PORT, Duration::from_secs(30)) {
                format!("http://127.0.0.1:{SERVER_PORT}")
            } else {
                "about:blank".to_string()
            };
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url.parse().unwrap()))
                .title("Oni")
                .inner_size(1100.0, 760.0)
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Oni");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(m) = handle.try_state::<Managed>() {
                for child in m.0.lock().unwrap().iter_mut() {
                    let _ = child.kill();
                }
            }
        }
    });
}
