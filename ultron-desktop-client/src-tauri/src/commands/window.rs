use tauri::{AppHandle, Emitter, Manager, PhysicalPosition};

const MAIN_WINDOW: &str = "main";
const WIDGET_WINDOW: &str = "nexus-widget";

fn get_windows(app: &AppHandle) -> Result<(tauri::WebviewWindow, tauri::WebviewWindow), String> {
    let main_window = app
        .get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?;
    let widget_window = app
        .get_webview_window(WIDGET_WINDOW)
        .ok_or_else(|| "NEXUS widget window not found".to_string())?;

    Ok((main_window, widget_window))
}

pub fn position_widget(widget_window: &tauri::WebviewWindow) -> Result<(), String> {
    let monitor = widget_window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| widget_window.primary_monitor().ok().flatten())
        .or_else(|| {
            widget_window
                .app_handle()
                .get_webview_window(MAIN_WINDOW)
                .and_then(|main| main.current_monitor().ok().flatten())
        })
        .or_else(|| {
            widget_window
                .available_monitors()
                .ok()
                .and_then(|mons| mons.into_iter().next())
        })
        .ok_or_else(|| "No monitor available for the NEXUS widget".to_string())?;

    let monitor_position = monitor.position();
    let monitor_size = monitor.size();
    let widget_size = widget_window.outer_size().map_err(|e| e.to_string())?;
    let margin = 24_i32;
    let x = monitor_position.x + monitor_size.width as i32 - widget_size.width as i32 - margin;
    let y = monitor_position.y + monitor_size.height as i32 - widget_size.height as i32 - margin;

    widget_window
        .set_position(PhysicalPosition::new(x.max(monitor_position.x), y.max(monitor_position.y)))
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn position_widget_cmd(app: AppHandle) -> Result<(), String> {
    let widget_window = app
        .get_webview_window(WIDGET_WINDOW)
        .ok_or_else(|| "NEXUS widget window not found".to_string())?;
    position_widget(&widget_window)
}

#[tauri::command]
pub async fn minimize_nexus(app: AppHandle) -> Result<(), String> {
    let (main_window, widget_window) = get_windows(&app)?;

    // Main application minimize
    main_window.minimize().map_err(|e| e.to_string())?;

    // Floating AI widget show
    widget_window.show().map_err(|e| e.to_string())?;

    widget_window.set_always_on_top(true).map_err(|e| e.to_string())?;

    // Best-effort positioning without crashing if OS monitor info is transient
    let _ = position_widget(&widget_window);

    Ok(())
}

#[tauri::command]
pub async fn restore_nexus(app: AppHandle) -> Result<(), String> {
    let main_window = app
        .get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?;

    // Floating widget hide if present
    if let Some(widget_window) = app.get_webview_window(WIDGET_WINDOW) {
        let _ = widget_window.hide();
    }

    // Main window restore
    main_window.unminimize().map_err(|e| e.to_string())?;
    main_window.show().map_err(|e| e.to_string())?;
    main_window.set_focus().map_err(|e| e.to_string())?;

    Ok(())
}

#[tauri::command]
pub async fn toggle_nexus(app: AppHandle) -> Result<bool, String> {
    let (main_window, widget_window) = get_windows(&app)?;

    let is_minimized = main_window.is_minimized().map_err(|e| e.to_string())?;

    if is_minimized {
        // ==========================
        // MINIMIZED → RESTORE
        // ==========================
        widget_window.hide().map_err(|e| e.to_string())?;
        main_window.unminimize().map_err(|e| e.to_string())?;
        main_window.show().map_err(|e| e.to_string())?;
        main_window.set_focus().map_err(|e| e.to_string())?;
        Ok(false)
    } else {
        // ==========================
        // NORMAL → MINIMIZE
        // ==========================
        main_window.minimize().map_err(|e| e.to_string())?;
        widget_window.show().map_err(|e| e.to_string())?;
        widget_window.set_always_on_top(true).map_err(|e| e.to_string())?;
        let _ = position_widget(&widget_window);
        Ok(true)
    }
}

#[tauri::command]
pub async fn is_nexus_minimized(app: AppHandle) -> Result<bool, String> {
    app.get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?
        .is_minimized()
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn is_nexus_maximized(app: AppHandle) -> Result<bool, String> {
    app.get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?
        .is_maximized()
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn maximize_nexus(app: AppHandle) -> Result<(), String> {
    let main_window = app
        .get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?;

    if let Some(widget_window) = app.get_webview_window(WIDGET_WINDOW) {
        let _ = widget_window.hide();
    }

    main_window.maximize().map_err(|e| e.to_string())?;
    main_window.show().map_err(|e| e.to_string())?;
    main_window.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn unmaximize_nexus(app: AppHandle) -> Result<(), String> {
    let main_window = app
        .get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main NEXUS window not found".to_string())?;

    main_window.unminimize().map_err(|e| e.to_string())?;
    main_window.show().map_err(|e| e.to_string())?;
    main_window.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn show_main_window(app: AppHandle) -> Result<(), String> {
    let main_window = app
        .get_webview_window(MAIN_WINDOW)
        .ok_or_else(|| "Main ULTRON window not found".to_string())?;

    if let Some(widget_window) = app.get_webview_window(WIDGET_WINDOW) {
        let _ = widget_window.hide();
    }

    main_window.unminimize().map_err(|e| e.to_string())?;
    main_window.show().map_err(|e| e.to_string())?;
    main_window.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn toggle_spotlight_window(app: AppHandle) -> Result<bool, String> {
    if let Some(spotlight_window) = app.get_webview_window("spotlight") {
        let visible = spotlight_window.is_visible().unwrap_or(false);
        if visible {
            spotlight_window.hide().map_err(|e| e.to_string())?;
            return Ok(false);
        }
        spotlight_window.show().map_err(|e| e.to_string())?;
        spotlight_window.set_focus().map_err(|e| e.to_string())?;
        return Ok(true);
    }

    show_main_window(app.clone()).await?;
    let _ = app.emit("ultron-toggle-spotlight", true);
    Ok(true)
}

#[derive(serde::Serialize, serde::Deserialize, Clone, Debug)]
pub struct ActiveWindowInfo {
    pub title: String,
    pub process: String,
    pub class_name: String,
}

pub fn is_desktop_window(title: &str, proc: &str, class_name: &str) -> bool {
    let p = proc.to_ascii_lowercase();
    let is_explorer = p == "explorer.exe" || p == "explorer";
    let is_desktop_class = class_name == "Progman" || class_name == "WorkerW";
    is_explorer && is_desktop_class && (title.is_empty() || title == "Desktop")
}

pub fn is_window_blocked(title: &str, proc: &str, class_name: &str) -> (bool, &'static str) {
    if proc.is_empty() {
        return (true, "indeterminate_process");
    }
    if title.is_empty() {
        if is_desktop_window(title, proc, class_name) {
            return (false, "");
        }
        return (true, "indeterminate_title");
    }
    if is_sensitive_window_internal(title, proc) {
        return (true, "sensitive_window");
    }
    (false, "")
}

#[tauri::command]
pub fn get_active_window() -> ActiveWindowInfo {
    #[cfg(target_os = "windows")]
    {
        unsafe {
            let hwnd = windows_sys::Win32::UI::WindowsAndMessaging::GetForegroundWindow();
            if hwnd.is_null() {
                return ActiveWindowInfo {
                    title: String::new(),
                    process: String::new(),
                    class_name: String::new(),
                };
            }
            let mut title_buf = [0u16; 512];
            let len = windows_sys::Win32::UI::WindowsAndMessaging::GetWindowTextW(hwnd, title_buf.as_mut_ptr(), 512);

            let mut class_buf = [0u16; 256];
            let class_len = windows_sys::Win32::UI::WindowsAndMessaging::GetClassNameW(hwnd, class_buf.as_mut_ptr(), 256);
            let class_name = if class_len > 0 {
                String::from_utf16_lossy(&class_buf[..class_len as usize])
            } else {
                String::new()
            };

            let mut pid = 0u32;
            windows_sys::Win32::UI::WindowsAndMessaging::GetWindowThreadProcessId(hwnd, &mut pid);

            let mut process = String::new();
            if pid > 0 {
                let mut system = sysinfo::System::new();
                system.refresh_processes(sysinfo::ProcessesToUpdate::Some(&[sysinfo::Pid::from_u32(pid)]), true);
                if let Some(proc) = system.process(sysinfo::Pid::from_u32(pid)) {
                    process = proc.name().to_string_lossy().to_string();
                }
            }

            let title = if len > 0 {
                String::from_utf16_lossy(&title_buf[..len as usize])
            } else if is_desktop_window("", &process, &class_name) {
                "Desktop".to_string()
            } else {
                String::new()
            };

            ActiveWindowInfo { title, process, class_name }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        ActiveWindowInfo {
            title: String::new(),
            process: String::new(),
            class_name: String::new(),
        }
    }
}

#[derive(serde::Serialize, serde::Deserialize, Clone, Debug)]
pub struct StreamFrameResult {
    pub data: String,
    pub foreground: String,
    pub process_name: String,
    pub class_name: String,
    pub blocked: Option<String>,
}

pub fn is_sensitive_window_internal(title: &str, proc: &str) -> bool {
    let lower_title = title.to_lowercase();
    let lower_proc = proc.to_lowercase();
    let combined = format!("{} {}", lower_proc, lower_title);

    let patterns = [
        "1password", "bitwarden", "keepass", "lastpass", "dashlane", "enpass", "nordpass", "keeper",
        "password", "passwords",
        "chase", "paypal", "wells fargo", "bank of america", "hdfc", "icici", "sbi", "citibank", "stripe", "barclays", "hsbc", "venmo",
        "authenticator", "authy", "yubikey", "duo mobile",
        "outlook", "thunderbird", "mailspring", "protonmail",
    ];

    for pat in patterns {
        if combined.contains(pat) {
            return true;
        }
    }
    false
}

#[tauri::command(async)]
pub fn capture_streaming_frame() -> Result<StreamFrameResult, String> {
    let active = get_active_window();

    // 1. Shield check BEFORE touching any pixels (0.05ms)
    let (blocked, reason) = is_window_blocked(&active.title, &active.process, &active.class_name);
    if blocked {
        return Ok(StreamFrameResult {
            data: String::new(),
            foreground: active.title,
            process_name: active.process,
            class_name: active.class_name,
            blocked: Some(reason.to_string()),
        });
    }

    // 2. High-speed primary monitor capture via DirectX/xcap (<8ms)
    let monitors = xcap::Monitor::all().map_err(|e| e.to_string())?;
    let monitor = monitors
        .into_iter()
        .find(|m| m.is_primary().unwrap_or(false))
        .or_else(|| xcap::Monitor::all().ok()?.into_iter().next())
        .ok_or_else(|| "No monitor found".to_string())?;

    let rgba_img = monitor.capture_image().map_err(|e| e.to_string())?;
    let physical_width = rgba_img.width();
    let physical_height = rgba_img.height();

    // 3. Fast Nearest scale to max 1280px (<0.8ms)
    let max_dim = 1280.0f32;
    let max_current = physical_width.max(physical_height) as f32;
    let img_to_encode = if max_current > max_dim {
        let scale = max_dim / max_current;
        let target_w = ((physical_width as f32 * scale).round() as u32).max(1);
        let target_h = ((physical_height as f32 * scale).round() as u32).max(1);
        image::imageops::resize(
            &rgba_img,
            target_w,
            target_h,
            image::imageops::FilterType::Nearest,
        )
    } else {
        rgba_img
    };

    let mut buffer = Vec::with_capacity(96 * 1024);
    let mut cursor = std::io::Cursor::new(&mut buffer);

    // 4. Fast lightweight JPEG compression with quality 60 (<3ms, ~35KB payload)
    let mut encoder = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut cursor, 60);
    encoder.encode_image(&img_to_encode).map_err(|e| e.to_string())?;

    use base64::Engine;
    let b64 = base64::prelude::BASE64_STANDARD.encode(&buffer);

    Ok(StreamFrameResult {
        data: b64,
        foreground: active.title,
        process_name: active.process,
        class_name: active.class_name,
        blocked: None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_desktop_allowed() {
        // (1) desktop (explorer.exe, desktop class Progman or WorkerW, empty title) allowed
        let (blocked, _) = is_window_blocked("", "explorer.exe", "Progman");
        assert!(!blocked, "Desktop with Progman must be allowed");
        let (blocked, _) = is_window_blocked("", "explorer.exe", "WorkerW");
        assert!(!blocked, "Desktop with WorkerW must be allowed");
        let (blocked, _) = is_window_blocked("Desktop", "explorer.exe", "Progman");
        assert!(!blocked, "Desktop titled 'Desktop' must be allowed");
    }

    #[test]
    fn test_other_process_with_empty_title_blocked() {
        // (2) any other process with an empty title blocked (fail-closed)
        let (blocked, reason) = is_window_blocked("", "notepad.exe", "Notepad");
        assert!(blocked, "Notepad with empty title must be blocked");
        assert_eq!(reason, "indeterminate_title");

        let (blocked, reason) = is_window_blocked("", "chrome.exe", "Chrome_WidgetWin_1");
        assert!(blocked, "Chrome with empty title must be blocked");
        assert_eq!(reason, "indeterminate_title");
    }

    #[test]
    fn test_empty_process_and_empty_title_blocked() {
        // (3) empty process and empty title blocked
        let (blocked, reason) = is_window_blocked("", "", "");
        assert!(blocked, "Empty process and empty title must be blocked");
        assert_eq!(reason, "indeterminate_process");
    }

    #[test]
    fn test_file_explorer_passwords_goes_through_sensitive_check() {
        // (4) a File Explorer window titled "Passwords" goes through normal sensitive check and is blocked
        let (blocked, reason) = is_window_blocked("Passwords", "explorer.exe", "CabinetWClass");
        assert!(blocked, "File Explorer with Passwords title must be blocked");
        assert_eq!(reason, "sensitive_window");

        // Non-sensitive File Explorer window is allowed
        let (blocked, _) = is_window_blocked("Documents", "explorer.exe", "CabinetWClass");
        assert!(!blocked, "Normal File Explorer must be allowed");
    }

    #[test]
    fn test_get_active_window_error_blocked() {
        // (5) get_active_window error (represented by empty info / indeterminate) is blocked
        let info = ActiveWindowInfo {
            title: String::new(),
            process: String::new(),
            class_name: String::new(),
        };
        let (blocked, reason) = is_window_blocked(&info.title, &info.process, &info.class_name);
        assert!(blocked, "Window info from error must be blocked");
        assert_eq!(reason, "indeterminate_process");
    }

    #[test]
    fn test_shared_fixture_titles() {
        let sensitive = [
            ("1Password - Vault", "1password"),
            ("Bitwarden - Master Vault", "bitwarden"),
            ("KeePassXC - Passwords", "keepassxc"),
            ("LastPass", "chrome"),
            ("Dashlane", "dashlane"),
            ("Enpass", "enpass"),
            ("NordPass", "nordpass"),
            ("Keeper", "keeper"),
            ("Passwords", "explorer.exe"),
            ("Chase Online - Accounts", "chrome"),
            ("PayPal: Checkout", "chrome"),
            ("Wells Fargo", "chrome"),
            ("Bank of America", "msedge"),
            ("Google Authenticator", "authenticator"),
            ("Authy", "authy"),
            ("Outlook - user@company.com", "outlook"),
            ("ProtonMail", "protonmail"),
        ];
        for (t, p) in sensitive {
            assert!(is_sensitive_window_internal(t, p), "Expected sensitive: {} ({})", t, p);
        }

        let safe = [
            ("Visual Studio Code - project", "code"),
            ("Google Chrome - Python Docs", "chrome"),
            ("Notepad - notes.txt", "notepad"),
            ("File Explorer - Documents", "explorer.exe"),
        ];
        for (t, p) in safe {
            assert!(!is_sensitive_window_internal(t, p), "Expected safe: {} ({})", t, p);
        }
    }
}
