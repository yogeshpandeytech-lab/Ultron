//! Starts the ULTRON backend when the app opens, so the owner no longer has to run it in a terminal.
//!
//! - If something already answers on 127.0.0.1:8000 (for example a backend started by hand), nothing is started.
//! - Otherwise the backend is looked for, in this order:
//!   1. the folder in the `ULTRON_BACKEND_DIR` environment variable,
//!   2. a packed `ultron-backend.exe` next to the app (the installer build),
//!   3. a `BotBackend` folder beside one of the app's parent folders (the developer checkout), run with its
//!      own `.venv` Python and `run_backend.py`.
//! - The backend runs without a console window. Only the backend this app started is stopped when the app exits.

use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

const BACKEND_ADDR: &str = "127.0.0.1:8000";
const PACKED_EXE: &str = "ultron-backend.exe";

static STARTED_BY_APP: Mutex<Option<Child>> = Mutex::new(None);

fn backend_is_up() -> bool {
    let addr: SocketAddr = BACKEND_ADDR.parse().expect("valid backend address");
    TcpStream::connect_timeout(&addr, Duration::from_millis(400)).is_ok()
}

/// The program to run and the folder to run it in.
fn find_backend() -> Option<(PathBuf, Vec<String>, PathBuf)> {
    if let Ok(dir) = std::env::var("ULTRON_BACKEND_DIR") {
        if let Some(found) = backend_in(Path::new(&dir)) {
            return Some(found);
        }
    }
    let exe = std::env::current_exe().ok()?;
    let app_dir = exe.parent()?;
    let packed = app_dir.join(PACKED_EXE);
    if packed.is_file() {
        return Some((packed, vec![], app_dir.to_path_buf()));
    }
    // Developer checkout: the app is built under ultron-desktop-client/src-tauri/target/<profile>/.
    for parent in app_dir.ancestors() {
        if let Some(found) = backend_in(&parent.join("BotBackend")) {
            return Some(found);
        }
    }
    None
}

fn backend_in(dir: &Path) -> Option<(PathBuf, Vec<String>, PathBuf)> {
    let python = dir.join(".venv").join("Scripts").join("python.exe");
    let script = dir.join("run_backend.py");
    if python.is_file() && script.is_file() {
        return Some((python, vec![script.to_string_lossy().into_owned()], dir.to_path_buf()));
    }
    let packed = dir.join(PACKED_EXE);
    if packed.is_file() {
        return Some((packed, vec![], dir.to_path_buf()));
    }
    None
}

/// Called once when the app starts. Runs in its own thread so the window opens at once.
pub fn start_if_needed() {
    std::thread::spawn(|| {
        if backend_is_up() {
            eprintln!("[backend] ULTRON backend already running; not starting another");
            return;
        }
        let Some((program, args, dir)) = find_backend() else {
            eprintln!("[backend] ULTRON backend not found; start it by hand (BotBackend\\run_backend.py)");
            return;
        };
        let mut command = Command::new(&program);
        command.args(&args).current_dir(&dir).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        match command.spawn() {
            Ok(child) => {
                eprintln!("[backend] Started ULTRON backend from {}", dir.display());
                if let Ok(mut slot) = STARTED_BY_APP.lock() {
                    *slot = Some(child);
                }
            }
            Err(err) => eprintln!("[backend] Could not start ULTRON backend: {err}"),
        }
    });
}

/// Called when the app exits: stops the backend only if this app started it.
pub fn stop_if_started_here() {
    if let Ok(mut slot) = STARTED_BY_APP.lock() {
        if let Some(mut child) = slot.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}
