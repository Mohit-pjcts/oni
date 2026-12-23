//! Oni desktop shell. Starts `oni-server` if nothing is listening on its port, opens the window on the
//! dashboard the backend serves (`npm run build:served`), and stops the server when the app quits, if it
//! started it. The server brings up and takes along everything else: the tools and Stage (`oni.family`).

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

const SERVER_PORT: u16 = 8765;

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

/// Ask first, so that it can take the others along; `kill` is for one that does not answer.
fn stop(child: &mut Child) {
    let _ = Command::new("/bin/kill").arg(child.id().to_string()).status();
    let start = Instant::now();
    while start.elapsed() < Duration::from_secs(10) {
        if let Ok(Some(_)) = child.try_wait() {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let _ = child.kill();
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
            if !listening(SERVER_PORT) {
                if let Some(child) = spawn("oni-server", &root) {
                    managed.0.lock().unwrap().push(child);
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
                    stop(child);
                }
            }
        }
    });
}
