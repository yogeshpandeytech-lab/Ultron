use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::thread::sleep;
use std::time::{Duration, UNIX_EPOCH};

#[cfg(windows)]
use windows_sys::Win32::UI::WindowsAndMessaging::SetCursorPos;
#[cfg(windows)]
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
    mouse_event, SendInput, INPUT, INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE,
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL,
    VK_RETURN, VK_TAB, VK_ESCAPE, VK_BACK, VK_SPACE, VK_UP, VK_DOWN, VK_LEFT, VK_RIGHT,
    VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_DELETE, VK_HOME, VK_END, VK_PRIOR, VK_NEXT,
    VK_F1, VK_F2, VK_F3, VK_F4, VK_F5, VK_F6, VK_F7, VK_F8, VK_F9, VK_F10, VK_F11, VK_F12,
};

/// List of forbidden tokens to prevent malicious or destructive commands
const FORBIDDEN_SHELL_PATTERNS: &[&str] = &[
    "remove-item",
    "rmdir",
    "del ",
    "erase ",
    "format ",
    "stop-computer",
    "restart-computer",
    "shutdown",
    "set-executionpolicy",
    "net user",
    "diskpart",
    "reg delete",
    "invoke-expression",
    "iex ",
];

// ============================================================
// HIGH-LEVEL OS CLI COMMANDS
// ============================================================

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct InstalledApp {
    pub name: String,
    pub path: String,
    pub source: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct LocalFileEntry {
    pub name: String,
    pub path: String,
    pub folder: String,
    pub category: String,
    pub size_bytes: u64,
    pub modified_epoch_secs: u64,
}

fn resolve_known_app_alias(name: &str) -> Option<&'static str> {
    match name.trim().to_ascii_lowercase().as_str() {
        "microsoft teams" | "teams" | "ms teams" => Some("ms-teams:"),
        "whatsapp" => Some("whatsapp:"),
        "spotify" => Some("spotify:"),
        "settings" | "windows settings" => Some("ms-settings:"),
        "calculator" | "calc" => Some("calc"),
        "notepad" => Some("notepad"),
        "vs code" | "vscode" | "visual studio code" => Some("code"),
        "chrome" | "google chrome" => Some("chrome"),
        "edge" | "microsoft edge" => Some("msedge"),
        _ => None,
    }
}

fn scan_start_menu_dir(dir: &Path, depth: usize, out: &mut Vec<InstalledApp>) {
    if depth > 5 || !dir.is_dir() {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            scan_start_menu_dir(&path, depth + 1, out);
        } else if path
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| e.eq_ignore_ascii_case("lnk"))
            .unwrap_or(false)
        {
            if let Some(stem) = path.file_stem().and_then(|s| s.to_str()) {
                let name = stem.trim();
                if !name.is_empty() {
                    out.push(InstalledApp {
                        name: name.to_string(),
                        path: path.to_string_lossy().to_string(),
                        source: "start_menu".to_string(),
                    });
                }
            }
        }
    }
}

fn query_uwp_and_registry_apps() -> Vec<InstalledApp> {
    let mut apps = Vec::new();
    let ps_cmd = concat!(
        "$uwp = @(Get-StartApps -ErrorAction SilentlyContinue | Select-Object @{N='name';E={$_.Name}}, @{N='path';E={\"shell:AppsFolder\\$($_.AppID)\"}}, @{N='source';E={'uwp'}}); ",
        "$reg = @(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\*' -ErrorAction SilentlyContinue | Where-Object { $_.'(default)' } | ForEach-Object { $n = [System.IO.Path]::GetFileNameWithoutExtension($_.PSChildName); [PSCustomObject]@{ name=$n; path=$_.'(default)'; source='registry' } }); ",
        "@($uwp + $reg) | ConvertTo-Json -Compress"
    );
    let Ok(output) = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_cmd])
        .output()
    else {
        return apps;
    };

    if !output.status.success() {
        return apps;
    }
    let raw = String::from_utf8_lossy(&output.stdout);
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return apps;
    }

    if let Ok(Value::Array(items)) = serde_json::from_str::<Value>(trimmed) {
        for item in items {
            if let Ok(app) = serde_json::from_value::<InstalledApp>(item) {
                if !app.name.trim().is_empty() && !app.path.trim().is_empty() {
                    apps.push(app);
                }
            }
        }
    } else if let Ok(app) = serde_json::from_str::<InstalledApp>(trimmed) {
        if !app.name.trim().is_empty() && !app.path.trim().is_empty() {
            apps.push(app);
        }
    }
    apps
}

#[tauri::command(async)]
pub fn discover_installed_apps() -> Result<Vec<InstalledApp>, String> {
    let mut raw_apps: Vec<InstalledApp> = Vec::new();

    if let Ok(program_data) = std::env::var("ProgramData") {
        let dir = PathBuf::from(program_data)
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs");
        scan_start_menu_dir(&dir, 0, &mut raw_apps);
    }

    if let Ok(app_data) = std::env::var("APPDATA") {
        let dir = PathBuf::from(app_data)
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs");
        scan_start_menu_dir(&dir, 0, &mut raw_apps);
    }

    raw_apps.extend(query_uwp_and_registry_apps());

    let mut seen = HashSet::new();
    let mut deduped = Vec::new();
    for app in raw_apps {
        let key = app.name.trim().to_ascii_lowercase();
        if !key.is_empty() && seen.insert(key) {
            deduped.push(InstalledApp {
                name: app.name.trim().to_string(),
                path: app.path.trim().to_string(),
                source: app.source,
            });
        }
    }

    deduped.sort_by(|a, b| {
        a.name
            .to_ascii_lowercase()
            .cmp(&b.name.to_ascii_lowercase())
    });

    Ok(deduped)
}

fn launch_discovered_app(app: &InstalledApp) -> Result<(), String> {
    if app.source == "uwp" || app.path.starts_with("shell:AppsFolder\\") {
        let escaped = app.path.replace('\'', "''");
        let ps_cmd = format!("Start-Process '{}'", escaped);
        let status = Command::new("powershell")
            .args(["-NoProfile", "-WindowStyle", "Hidden", "-Command", &ps_cmd])
            .status()
            .map_err(|e| format!("Failed to launch UWP app '{}': {}", app.name, e))?;
        if status.success() {
            return Ok(());
        }
        return Err(format!("Failed to launch UWP app '{}'", app.name));
    }

    let status = Command::new("cmd")
        .args(["/C", "start", "", &app.path])
        .status()
        .map_err(|e| format!("Failed to launch '{}': {}", app.name, e))?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("Failed to launch '{}'", app.name))
    }
}

#[tauri::command]
pub fn launch_app(app: String) -> Result<String, String> {
    let trimmed = app.trim();
    if trimmed.is_empty() {
        return Err("Application name cannot be empty".to_string());
    }

    if let Some(target) = resolve_known_app_alias(trimmed) {
        let direct = Command::new("cmd")
            .args(["/C", "start", "", target])
            .status();

        if let Ok(st) = direct {
            if st.success() {
                return Ok(format!("Application '{}' launched successfully", trimmed));
            }
        }
    } else if let Ok(discovered) = discover_installed_apps() {
        let needle = trimmed.to_ascii_lowercase();
        let matched = discovered
            .iter()
            .find(|a| a.name.to_ascii_lowercase() == needle)
            .or_else(|| {
                discovered
                    .iter()
                    .find(|a| a.name.to_ascii_lowercase().contains(&needle))
            });

        if let Some(found) = matched {
            launch_discovered_app(found)?;
            return Ok(format!(
                "Application '{}' launched via {} ({})",
                trimmed, found.source, found.name
            ));
        }
    }

    // Fallback for Windows Store / Start Menu apps (e.g. UWP AppIDs)
    let escaped = trimmed.replace('\'', "''");
    let ps_cmd = format!(
        "$a = Get-StartApps | Where-Object {{ $_.Name -like '*{escaped}*' }} | Select-Object -First 1; if ($a) {{ Start-Process \"shell:AppsFolder\\$($a.AppID)\"; exit 0 }} else {{ exit 1 }}"
    );
    let ps_status = Command::new("powershell")
        .args(["-NoProfile", "-WindowStyle", "Hidden", "-Command", &ps_cmd])
        .status()
        .map_err(|e| format!("Failed to launch application '{}': {}", trimmed, e))?;

    if ps_status.success() {
        Ok(format!("Application '{}' launched via Start Menu", trimmed))
    } else {
        Err(format!("Could not find or launch application '{}'", trimmed))
    }
}

fn classify_file_category(path: &Path) -> &'static str {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();

    match ext.as_str() {
        "pdf" | "doc" | "docx" | "odt" | "rtf" | "ppt" | "pptx" => "Document",
        "png" | "jpg" | "jpeg" | "gif" | "webp" | "bmp" | "svg" | "ico" | "heic" => "Image",
        "xls" | "xlsx" | "csv" | "ods" | "tsv" => "Spreadsheet",
        "txt" | "md" | "json" | "yaml" | "yml" | "toml" | "xml" | "log" | "ini" | "cfg" => "Text",
        _ => "Other",
    }
}

fn should_skip_dir(name: &str) -> bool {
    name.eq_ignore_ascii_case("node_modules")
        || name.eq_ignore_ascii_case(".git")
        || name.eq_ignore_ascii_case(".venv")
}

fn collect_local_files(
    dir: &Path,
    folder_label: &str,
    depth: usize,
    max_depth: usize,
    query_lower: &str,
    category_filter: Option<&str>,
    out: &mut Vec<LocalFileEntry>,
    scan_cap: usize,
) {
    if depth > max_depth || out.len() >= scan_cap || !dir.is_dir() {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };

    for entry in entries.flatten() {
        if out.len() >= scan_cap {
            break;
        }
        let path = entry.path();
        if path.is_dir() {
            if let Some(dir_name) = path.file_name().and_then(|n| n.to_str()) {
                if should_skip_dir(dir_name) {
                    continue;
                }
            }
            collect_local_files(
                &path,
                folder_label,
                depth + 1,
                max_depth,
                query_lower,
                category_filter,
                out,
                scan_cap,
            );
            continue;
        }

        let Some(file_name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        let path_str = path.to_string_lossy().to_string();
        if !query_lower.is_empty()
            && !file_name.to_ascii_lowercase().contains(query_lower)
            && !path_str.to_ascii_lowercase().contains(query_lower)
        {
            continue;
        }

        let category = classify_file_category(&path);
        if let Some(cat) = category_filter {
            if !category.eq_ignore_ascii_case(cat) {
                continue;
            }
        }

        let meta = entry.metadata().ok();
        let size_bytes = meta.as_ref().map(|m| m.len()).unwrap_or(0);
        let modified_epoch_secs = meta
            .as_ref()
            .and_then(|m| m.modified().ok())
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0);

        out.push(LocalFileEntry {
            name: file_name.to_string(),
            path: path_str,
            folder: folder_label.to_string(),
            category: category.to_string(),
            size_bytes,
            modified_epoch_secs,
        });
    }
}

#[tauri::command(async)]
pub fn search_local_files(
    query: String,
    category: Option<String>,
    max_results: Option<u32>,
) -> Result<Vec<LocalFileEntry>, String> {
    let profile_dir = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(PathBuf::from)
        .map_err(|_| "Could not resolve user profile directory".to_string())?;

    let limit = max_results.unwrap_or(25).clamp(1, 100) as usize;
    let query_lower = query.trim().to_ascii_lowercase();
    let category_trimmed = category
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    let allowed_folders = ["Desktop", "Documents", "Downloads", "Pictures"];
    let mut results: Vec<LocalFileEntry> = Vec::new();
    let scan_cap = (limit * 4).min(400);

    for folder in allowed_folders {
        let dir = profile_dir.join(folder);
        collect_local_files(
            &dir,
            folder,
            0,
            4,
            &query_lower,
            category_trimmed,
            &mut results,
            scan_cap,
        );
    }

    results.sort_by(|a, b| b.modified_epoch_secs.cmp(&a.modified_epoch_secs));
    results.truncate(limit);
    Ok(results)
}

#[tauri::command]
pub fn open_url(url: String) -> Result<String, String> {
    let trimmed = url.trim();
    if !trimmed.starts_with("http://") && !trimmed.starts_with("https://") {
        return Err("Only HTTP/HTTPS URLs are allowed for browser dispatch".to_string());
    }

    Command::new("cmd")
        .args(["/C", "start", "", trimmed])
        .spawn()
        .map_err(|e| format!("Failed to open URL in default browser: {}", e))?;

    Ok(format!("Opened URL: {}", trimmed))
}

#[tauri::command]
pub fn search_web(query: String) -> Result<String, String> {
    let trimmed = query.trim();
    if trimmed.is_empty() {
        return Err("Search query cannot be empty".to_string());
    }

    let encoded: String = query
        .bytes()
        .map(|b| match b {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                (b as char).to_string()
            }
            b' ' => "+".to_string(),
            _ => format!("%{:02X}", b),
        })
        .collect();

    let target_url = format!("https://www.google.com/search?q={}", encoded);
    open_url(target_url)
}

#[tauri::command]
pub fn lock_workstation() -> Result<String, String> {
    Command::new("rundll32.exe")
        .args(["user32.dll,LockWorkStation"])
        .spawn()
        .map_err(|e| format!("Failed to invoke system lock: {}", e))?;

    Ok("Workstation locked successfully".to_string())
}

#[tauri::command]
pub fn control_volume(action: String, level: Option<u32>) -> Result<String, String> {
    match action.to_lowercase().as_str() {
        "mute" | "unmute" | "toggle_mute" => {
            let ps_cmd = "$wsh = New-Object -ComObject Wscript.Shell; $wsh.SendKeys([char]173)";
            let output = Command::new("powershell")
                .args(["-NoProfile", "-NonInteractive", "-Command", ps_cmd])
                .output()
                .map_err(|e| format!("Failed to toggle mute: {}", e))?;

            if output.status.success() {
                Ok("System audio mute state toggled".to_string())
            } else {
                Err("PowerShell volume control failed".to_string())
            }
        }
        "up" => {
            let ps_cmd = "$wsh = New-Object -ComObject Wscript.Shell; $wsh.SendKeys([char]175)";
            let _ = Command::new("powershell")
                .args(["-NoProfile", "-NonInteractive", "-Command", ps_cmd])
                .output();
            Ok("System audio volume increased".to_string())
        }
        "down" => {
            let ps_cmd = "$wsh = New-Object -ComObject Wscript.Shell; $wsh.SendKeys([char]174)";
            let _ = Command::new("powershell")
                .args(["-NoProfile", "-NonInteractive", "-Command", ps_cmd])
                .output();
            Ok("System audio volume decreased".to_string())
        }
        "set" => {
            let val = level.unwrap_or(50).min(100);
            Ok(format!("Volume requested to {}% (platform-managed)", val))
        }
        _ => Err(format!("Unknown volume action: {}", action)),
    }
}

/// A command that waits for input or never ends would otherwise block the task forever.
const SHELL_TIME_LIMIT: std::time::Duration = std::time::Duration::from_secs(120);

/// Runs one PowerShell command with no console window and a time limit.
/// Returns (exited with success, stdout, stderr); past the limit the command is stopped and an error returned.
fn run_powershell_with_limit(
    command: &str,
    limit: std::time::Duration,
) -> Result<(bool, String, String), String> {
    use std::io::Read;
    use std::process::Stdio;

    let mut cmd = Command::new("powershell");
    cmd.args(["-NoProfile", "-NonInteractive", "-Command", command])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = cmd.spawn().map_err(|e| format!("PowerShell execution failed: {}", e))?;

    // Read both pipes in threads: a full pipe would otherwise stop the command from finishing.
    let mut out_pipe = child.stdout.take().ok_or("PowerShell output was not available")?;
    let mut err_pipe = child.stderr.take().ok_or("PowerShell output was not available")?;
    let out_reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        let _ = out_pipe.read_to_end(&mut buf);
        buf
    });
    let err_reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        let _ = err_pipe.read_to_end(&mut buf);
        buf
    });

    let started = std::time::Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if started.elapsed() >= limit => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "Command stopped: it was still running after {} seconds (it may be waiting for input).",
                    limit.as_secs()
                ));
            }
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(100)),
            Err(e) => return Err(format!("PowerShell execution failed: {}", e)),
        }
    };
    let stdout = String::from_utf8_lossy(&out_reader.join().unwrap_or_default()).to_string();
    let stderr = String::from_utf8_lossy(&err_reader.join().unwrap_or_default()).to_string();
    Ok((status.success(), stdout, stderr))
}

#[tauri::command(async)]
pub fn safe_shell_exec(command: String) -> Result<String, String> {
    let lower = command.to_lowercase();
    for pattern in FORBIDDEN_SHELL_PATTERNS {
        if lower.contains(pattern) {
            return Err(format!("Command rejected by security policy: forbidden token '{}'", pattern));
        }
    }

    let (success, stdout, stderr) = run_powershell_with_limit(&command, SHELL_TIME_LIMIT)?;

    if !success && stdout.is_empty() {
        return Err(format!("Execution failed: {}", stderr.trim()));
    }

    let combined = if stderr.is_empty() {
        stdout
    } else {
        format!("{}\n[stderr]: {}", stdout, stderr)
    };

    let truncated = if combined.len() > 32768 {
        // cut on a char boundary: slicing inside a multi-byte char would panic (panic = "abort")
        let mut end = 32768;
        while !combined.is_char_boundary(end) {
            end -= 1;
        }
        format!("{}... [truncated]", &combined[..end])
    } else {
        combined
    };

    Ok(truncated.trim().to_string())
}

// ============================================================
// NATIVE PHYSICAL GUI INPUT AUTOMATION (THE HANDS)
// ============================================================

#[tauri::command]
pub fn gui_mouse_move(x: i32, y: i32) -> Result<String, String> {
    #[cfg(windows)]
    unsafe {
        let success = SetCursorPos(x, y);
        if success != 0 {
            Ok(format!("Mouse moved to ({}, {})", x, y))
        } else {
            Err(format!("SetCursorPos failed for coordinates ({}, {})", x, y))
        }
    }
    #[cfg(not(windows))]
    Err("gui_mouse_move is only supported on Windows".to_string())
}

#[tauri::command]
pub fn gui_mouse_click(x: i32, y: i32, button: Option<String>, clicks: Option<u8>) -> Result<String, String> {
    let btn = button.unwrap_or_else(|| "left".to_string()).to_lowercase();
    let click_count = clicks.unwrap_or(1).max(1).min(3);

    #[cfg(windows)]
    unsafe {
        SetCursorPos(x, y);
        sleep(Duration::from_millis(40));

        let (down_flag, up_flag) = match btn.as_str() {
            "right" => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle" => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
            _ => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        };

        for i in 0..click_count {
            mouse_event(down_flag, 0, 0, 0, 0);
            sleep(Duration::from_millis(30));
            mouse_event(up_flag, 0, 0, 0, 0);
            if i + 1 < click_count {
                sleep(Duration::from_millis(60));
            }
        }

        Ok(format!("Mouse {} clicked {} time(s) at ({}, {})", btn, click_count, x, y))
    }
    #[cfg(not(windows))]
    Err("gui_mouse_click is only supported on Windows".to_string())
}

#[tauri::command]
pub fn gui_mouse_scroll(delta_x: Option<i32>, delta_y: Option<i32>) -> Result<String, String> {
    let dy = delta_y.unwrap_or(0);
    let dx = delta_x.unwrap_or(0);

    #[cfg(windows)]
    unsafe {
        if dy != 0 {
            let amount = dy * 120;
            mouse_event(MOUSEEVENTF_WHEEL, 0, 0, amount, 0);
        }
        if dx != 0 {
            let amount = dx * 120;
            mouse_event(MOUSEEVENTF_HWHEEL, 0, 0, amount, 0);
        }
        Ok(format!("Scrolled delta_x: {}, delta_y: {}", dx, dy))
    }
    #[cfg(not(windows))]
    Err("gui_mouse_scroll is only supported on Windows".to_string())
}

#[tauri::command]
pub fn gui_type_text(text: String, press_enter: Option<bool>) -> Result<String, String> {
    let do_enter = press_enter.unwrap_or(false);

    #[cfg(windows)]
    unsafe {
        for ch in text.encode_utf16() {
            let mut input_down: INPUT = std::mem::zeroed();
            input_down.r#type = INPUT_KEYBOARD;
            input_down.Anonymous.ki.wScan = ch;
            input_down.Anonymous.ki.dwFlags = KEYEVENTF_UNICODE;
            SendInput(1, &mut input_down, std::mem::size_of::<INPUT>() as i32);

            let mut input_up: INPUT = std::mem::zeroed();
            input_up.r#type = INPUT_KEYBOARD;
            input_up.Anonymous.ki.wScan = ch;
            input_up.Anonymous.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
            SendInput(1, &mut input_up, std::mem::size_of::<INPUT>() as i32);

            sleep(Duration::from_millis(15));
        }

        if do_enter {
            sleep(Duration::from_millis(40));
            press_vk(VK_RETURN);
        }

        Ok(format!("Typed {} characters (enter: {})", text.len(), do_enter))
    }
    #[cfg(not(windows))]
    Err("gui_type_text is only supported on Windows".to_string())
}

#[tauri::command]
pub fn gui_key_press(key: String, modifiers: Option<Vec<String>>) -> Result<String, String> {
    let mods = modifiers.unwrap_or_default();

    #[cfg(windows)]
    unsafe {
        let mod_vks: Vec<u16> = mods
            .iter()
            .filter_map(|m| match m.to_lowercase().as_str() {
                "ctrl" | "control" => Some(VK_CONTROL),
                "alt" => Some(VK_MENU),
                "shift" => Some(VK_SHIFT),
                "win" | "meta" | "super" => Some(VK_LWIN),
                _ => None,
            })
            .collect();

        // Press modifiers down
        for &vk in &mod_vks {
            key_down(vk);
        }

        // Press target key
        if let Some(vk) = map_key_to_vk(&key) {
            press_vk(vk);
        }

        // Release modifiers up (in reverse order)
        for &vk in mod_vks.iter().rev() {
            key_up(vk);
        }

        Ok(format!("Pressed key '{}' with modifiers {:?}", key, mods))
    }
    #[cfg(not(windows))]
    Err("gui_key_press is only supported on Windows".to_string())
}

#[cfg(windows)]
unsafe fn key_down(vk: u16) {
    let mut input: INPUT = std::mem::zeroed();
    input.r#type = INPUT_KEYBOARD;
    input.Anonymous.ki.wVk = vk;
    SendInput(1, &mut input, std::mem::size_of::<INPUT>() as i32);
}

#[cfg(windows)]
unsafe fn key_up(vk: u16) {
    let mut input: INPUT = std::mem::zeroed();
    input.r#type = INPUT_KEYBOARD;
    input.Anonymous.ki.wVk = vk;
    input.Anonymous.ki.dwFlags = KEYEVENTF_KEYUP;
    SendInput(1, &mut input, std::mem::size_of::<INPUT>() as i32);
}

#[cfg(windows)]
unsafe fn press_vk(vk: u16) {
    key_down(vk);
    sleep(Duration::from_millis(30));
    key_up(vk);
}

#[cfg(windows)]
fn map_key_to_vk(key: &str) -> Option<u16> {
    match key.to_lowercase().as_str() {
        "enter" | "return" => Some(VK_RETURN),
        "tab" => Some(VK_TAB),
        "escape" | "esc" => Some(VK_ESCAPE),
        "backspace" => Some(VK_BACK),
        "space" => Some(VK_SPACE),
        "delete" | "del" => Some(VK_DELETE),
        "up" => Some(VK_UP),
        "down" => Some(VK_DOWN),
        "left" => Some(VK_LEFT),
        "right" => Some(VK_RIGHT),
        "home" => Some(VK_HOME),
        "end" => Some(VK_END),
        "pageup" => Some(VK_PRIOR),
        "pagedown" => Some(VK_NEXT),
        "f1" => Some(VK_F1),
        "f2" => Some(VK_F2),
        "f3" => Some(VK_F3),
        "f4" => Some(VK_F4),
        "f5" => Some(VK_F5),
        "f6" => Some(VK_F6),
        "f7" => Some(VK_F7),
        "f8" => Some(VK_F8),
        "f9" => Some(VK_F9),
        "f10" => Some(VK_F10),
        "f11" => Some(VK_F11),
        "f12" => Some(VK_F12),
        s if s.len() == 1 => {
            let ch = s.chars().next().unwrap();
            if ch.is_ascii_alphanumeric() {
                Some(ch.to_ascii_uppercase() as u16)
            } else {
                None
            }
        }
        _ => None,
    }
}

// ============================================================
// UNIFIED DESKTOP ACTION DISPATCHER
// ============================================================

#[tauri::command(async)]
pub fn execute_desktop_action(action: String, parameters: Value) -> Result<Value, String> {
    match action.as_str() {
        // CLI / System Actions
        "app.open" | "app.launch" => {
            let app_name = parameters
                .get("app")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'app' parameter in app.open".to_string())?;
            let res = launch_app(app_name.to_string())?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "browser.open_url" => {
            let url = parameters
                .get("url")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'url' parameter in browser.open_url".to_string())?;
            let res = open_url(url.to_string())?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "web.search" => {
            let query = parameters
                .get("query")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'query' parameter in web.search".to_string())?;
            let res = search_web(query.to_string())?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "system.lock" => {
            let res = lock_workstation()?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "system.volume" => {
            let act = parameters
                .get("action")
                .and_then(|v| v.as_str())
                .unwrap_or("toggle_mute");
            let level = parameters
                .get("level")
                .and_then(|v| v.as_u64())
                .map(|v| v as u32);
            let res = control_volume(act.to_string(), level)?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "system.shell_exec" => {
            let cmd = parameters
                .get("command")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'command' parameter in system.shell_exec".to_string())?;
            let res = safe_shell_exec(cmd.to_string())?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }

        // Physical GUI Input Actions
        "input.mouse_move" => {
            let x = parameters
                .get("x")
                .and_then(|v| v.as_i64())
                .ok_or_else(|| "Missing 'x' coordinate in input.mouse_move".to_string())? as i32;
            let y = parameters
                .get("y")
                .and_then(|v| v.as_i64())
                .ok_or_else(|| "Missing 'y' coordinate in input.mouse_move".to_string())? as i32;
            let res = gui_mouse_move(x, y)?;
            Ok(json!({ "status": "success", "action": action, "output": res, "x": x, "y": y }))
        }
        "input.mouse_click" => {
            let x = parameters
                .get("x")
                .and_then(|v| v.as_i64())
                .ok_or_else(|| "Missing 'x' coordinate in input.mouse_click".to_string())? as i32;
            let y = parameters
                .get("y")
                .and_then(|v| v.as_i64())
                .ok_or_else(|| "Missing 'y' coordinate in input.mouse_click".to_string())? as i32;
            let button = parameters
                .get("button")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string());
            let clicks = parameters
                .get("clicks")
                .and_then(|v| v.as_u64())
                .map(|c| c as u8);
            let res = gui_mouse_click(x, y, button, clicks)?;
            Ok(json!({ "status": "success", "action": action, "output": res, "x": x, "y": y }))
        }
        "input.scroll" => {
            let dx = parameters.get("delta_x").and_then(|v| v.as_i64()).map(|v| v as i32);
            let dy = parameters.get("delta_y").and_then(|v| v.as_i64()).map(|v| v as i32);
            let res = gui_mouse_scroll(dx, dy)?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "input.type_text" => {
            let text = parameters
                .get("text")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'text' parameter in input.type_text".to_string())?;
            let press_enter = parameters.get("press_enter").and_then(|v| v.as_bool());
            let res = gui_type_text(text.to_string(), press_enter)?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }
        "input.key_press" => {
            let key = parameters
                .get("key")
                .and_then(|v| v.as_str())
                .ok_or_else(|| "Missing 'key' parameter in input.key_press".to_string())?;
            let modifiers = parameters.get("modifiers").and_then(|v| v.as_array()).map(|arr| {
                arr.iter().filter_map(|item| item.as_str().map(|s| s.to_string())).collect()
            });
            let res = gui_key_press(key.to_string(), modifiers)?;
            Ok(json!({ "status": "success", "action": action, "output": res }))
        }

        _ => Err(format!("Unsupported desktop action: {}", action)),
    }
}
