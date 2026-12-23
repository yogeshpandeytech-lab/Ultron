// Learn more about Tauri commands at https://tauri.app/develop/calling-rust/

use tauri::Manager;

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

mod computer;

use computer::ComputerService;

#[tauri::command(async)]
fn computer_observe(
    app: tauri::AppHandle,
) -> Result<computer::types::ScreenObservation, String> {
    let service = ComputerService::new();

    service.observe(&app)
}

#[tauri::command(async)]
fn computer_list_screens()
    -> Result<Vec<computer::types::ScreenInfo>, String>
{
    use computer::screen::ScreenAdapter;
    use computer::xcap_adapter::XCapScreenAdapter;

    let adapter = XCapScreenAdapter::new();

    adapter.list_screens()
}

#[tauri::command(async)]
fn system_info() -> computer::types::SystemInfo {
    ComputerService::new().system_info()
}


// ============================================================
// NEXUS WINDOW COMMANDS & OS EXECUTION
// ============================================================

mod backend_launcher;
mod commands;
pub mod emergency_stop;


// ============================================================
// TAURI APPLICATION
// ============================================================

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()

        .setup(|app| {
            backend_launcher::start_if_needed();
            emergency_stop::start_hook(app.handle().clone());
            if let Some(widget_window) = app.get_webview_window("nexus-widget") {
                widget_window.hide()?;
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                match event {
                    tauri::WindowEvent::Focused(focused) => {
                        if let Some(widget) = window.app_handle().get_webview_window("nexus-widget") {
                            if *focused {
                                // User is actively inside main application
                                let _ = widget.hide();
                            }
                            // Do NOT force-show always-on-top widget on every focus loss (e.g. clicking taskbar/Start),
                            // which can fight Windows Taskbar Z-order; show widget only on explicit minimize.
                        }
                    }
                    tauri::WindowEvent::Resized(_) => {
                        if let Some(widget) = window.app_handle().get_webview_window("nexus-widget") {
                            if let Ok(true) = window.is_minimized() {
                                // Application minimized
                                let _ = widget.show();
                                let _ = widget.set_always_on_top(true);
                                let _ = commands::window::position_widget(&widget);
                            } else if let Ok(true) = window.is_focused() {
                                let _ = widget.hide();
                            }
                        }
                    }
                    tauri::WindowEvent::CloseRequested { .. } => {
                        if let Some(widget) = window.app_handle().get_webview_window("nexus-widget") {
                            let _ = widget.hide();
                        }
                        let _ = emergency_stop::release_inputs();
                    }
                    _ => {}
                }
            }
        })

        // EXISTING PLUGIN — KEEP
        .plugin(tauri_plugin_opener::init())

        // EXISTING COMMANDS + NEW NEXUS OS COMMANDS
        .invoke_handler(tauri::generate_handler![
            // Existing
            greet,
            computer_observe,
            computer_list_screens,
            system_info,

            // NEXUS Window
            commands::window::minimize_nexus,
            commands::window::restore_nexus,
            commands::window::toggle_nexus,
            commands::window::is_nexus_minimized,
            commands::window::is_nexus_maximized,
            commands::window::maximize_nexus,
            commands::window::unmaximize_nexus,
            commands::window::show_main_window,
            commands::window::toggle_spotlight_window,
            commands::window::position_widget_cmd,
            commands::window::get_active_window,
            commands::window::capture_streaming_frame,

            // NEXUS OS Execution (The Hands)
            commands::os_exec::execute_desktop_action,
            commands::os_exec::discover_installed_apps,
            commands::os_exec::search_local_files,
            commands::os_exec::launch_app,
            commands::os_exec::open_url,
            commands::os_exec::search_web,
            commands::os_exec::lock_workstation,
            commands::os_exec::control_volume,
            commands::os_exec::safe_shell_exec,
            commands::os_exec::gui_mouse_move,
            commands::os_exec::gui_mouse_click,
            commands::os_exec::gui_mouse_scroll,
            commands::os_exec::gui_type_text,
            commands::os_exec::gui_key_press,

            // Emergency Stop (Kill Switch)
            emergency_stop::release_inputs,
            emergency_stop::trigger_emergency_stop,

            // Device Credentials (Windows Credential Manager)
            commands::credentials::set_device_secret,
            commands::credentials::get_device_secret,
            commands::credentials::delete_device_secret,
            commands::credentials::get_local_device_id,
            commands::credentials::set_local_device_id,
            commands::credentials::set_owner_login_credentials,
            commands::credentials::get_owner_login_credentials,
            commands::credentials::clear_owner_login_credentials,
        ])

        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(widget) = app_handle.get_webview_window("nexus-widget") {
                    let _ = widget.hide();
                }
                let _ = emergency_stop::release_inputs();
                backend_launcher::stop_if_started_here();
            }
        });
}
