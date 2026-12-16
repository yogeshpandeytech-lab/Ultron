// src-tauri/src/emergency_stop.rs
//! Emergency Stop (Kill Switch) system
//! Low-level keyboard hook (WH_KEYBOARD_LL) running on a dedicated thread.
//! Detects:
//! 1. Esc pressed 3 times within 1.2 seconds anywhere in Windows (ignoring LLKHF_INJECTED).
//! 2. Fallback hotkey: Ctrl + Alt + Shift + K.
//! On abort:
//! - Releases all held mouse buttons and modifier keys.
//! - Emits "emergency-stop" event to all Tauri webviews.

use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

#[derive(Debug, Clone)]
pub struct EscTracker {
    presses: Vec<Instant>,
    window_duration: Duration,
    required_count: usize,
}

impl EscTracker {
    pub fn new() -> Self {
        Self {
            presses: Vec::new(),
            window_duration: Duration::from_millis(1200),
            required_count: 3,
        }
    }

    pub fn with_config(window_ms: u64, required_count: usize) -> Self {
        Self {
            presses: Vec::new(),
            window_duration: Duration::from_millis(window_ms),
            required_count,
        }
    }

    /// Evaluates a key press.
    /// Returns true if this press completes 3 Esc presses within 1.2 seconds.
    pub fn process_key(&mut self, vk_code: u32, is_injected: bool, now: Instant) -> bool {
        if is_injected {
            return false;
        }
        // VK_ESCAPE is 0x1B (27)
        if vk_code != 0x1B {
            return false;
        }

        let window = self.window_duration;
        self.presses.retain(|&t| now.duration_since(t) <= window);
        self.presses.push(now);

        if self.presses.len() >= self.required_count {
            self.presses.clear();
            true
        } else {
            false
        }
    }
}

pub fn is_injected_event(flags: u32) -> bool {
    (flags & 0x01) != 0
}

static TRACKER: Mutex<Option<EscTracker>> = Mutex::new(None);
static APP_HANDLE: Mutex<Option<AppHandle>> = Mutex::new(None);

/// Triggers emergency stop: releases all held inputs and emits event to Tauri windows
pub fn trigger_stop(app: &AppHandle) {
    // Release physical inputs immediately
    release_all_inputs();

    // Emit emergency-stop event across all webview windows
    let _ = app.emit("emergency-stop", serde_json::json!({ "reason": "emergency_stop" }));
}

#[tauri::command]
pub fn release_inputs() -> Result<String, String> {
    release_all_inputs();
    Ok("Inputs released".to_string())
}

#[tauri::command]
pub fn trigger_emergency_stop(app: AppHandle) -> Result<String, String> {
    trigger_stop(&app);
    Ok("Emergency stop triggered".to_string())
}

#[cfg(windows)]
pub fn release_all_inputs() {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        keybd_event, mouse_event, KEYEVENTF_KEYUP,
        MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MIDDLEUP, MOUSEEVENTF_RIGHTUP,
        VK_CONTROL, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT,
    };

    unsafe {
        // Release mouse buttons
        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
        mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0);
        mouse_event(MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0);

        // Release modifier keys (Ctrl, Alt, Shift, LWin, RWin)
        let modifiers: [u8; 5] = [
            VK_CONTROL.0 as u8,
            VK_MENU.0 as u8,
            VK_SHIFT.0 as u8,
            VK_LWIN.0 as u8,
            VK_RWIN.0 as u8,
        ];
        for vk in modifiers {
            keybd_event(vk, 0, KEYEVENTF_KEYUP, 0);
        }
    }
}

#[cfg(not(windows))]
pub fn release_all_inputs() {}

#[cfg(windows)]
unsafe extern "system" fn low_level_keyboard_proc(
    n_code: i32,
    w_param: windows::Win32::Foundation::WPARAM,
    l_param: windows::Win32::Foundation::LPARAM,
) -> windows::Win32::Foundation::LRESULT {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        GetAsyncKeyState, VK_CONTROL, VK_MENU, VK_SHIFT,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, KBDLLHOOKSTRUCT, WM_KEYDOWN, WM_SYSKEYDOWN,
    };

    if n_code >= 0 {
        let msg = w_param.0 as u32;
        if msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN {
            let kbd = *(l_param.0 as *const KBDLLHOOKSTRUCT);
            let vk = kbd.vkCode;
            let flags = kbd.flags.0;
            let injected = is_injected_event(flags);

            let mut triggered = false;

            // 1. Check Esc x 3 within 1.2s (ignoring injected)
            if vk == 0x1B && !injected {
                if let Ok(mut lock) = TRACKER.lock() {
                    if let Some(tracker) = lock.as_mut() {
                        if tracker.process_key(vk, injected, Instant::now()) {
                            triggered = true;
                        }
                    }
                }
            }

            // 2. Check Fallback hotkey: Ctrl + Alt + Shift + K (vk 0x4B)
            if vk == 0x4B {
                let ctrl_down = (GetAsyncKeyState(VK_CONTROL.0 as i32) as u16 & 0x8000) != 0;
                let alt_down = (GetAsyncKeyState(VK_MENU.0 as i32) as u16 & 0x8000) != 0;
                let shift_down = (GetAsyncKeyState(VK_SHIFT.0 as i32) as u16 & 0x8000) != 0;
                if ctrl_down && alt_down && shift_down {
                    triggered = true;
                }
            }

            if triggered {
                if let Ok(app_lock) = APP_HANDLE.lock() {
                    if let Some(app) = app_lock.as_ref().cloned() {
                        std::thread::spawn(move || {
                            trigger_stop(&app);
                        });
                    }
                }
            }
        }
    }

    // Never swallow keys: pass through to all other applications
    CallNextHookEx(None, n_code, w_param, l_param)
}

#[cfg(windows)]
pub fn start_hook(app_handle: AppHandle) {
    use std::thread;
    use windows::Win32::UI::WindowsAndMessaging::{
        DispatchMessageW, GetMessageW, SetWindowsHookExW, TranslateMessage,
        MSG, WH_KEYBOARD_LL,
    };

    {
        let mut tracker_lock = TRACKER.lock().unwrap();
        *tracker_lock = Some(EscTracker::new());
    }
    {
        let mut handle_lock = APP_HANDLE.lock().unwrap();
        *handle_lock = Some(app_handle);
    }

    thread::spawn(move || {
        unsafe {
            let hook = SetWindowsHookExW(
                WH_KEYBOARD_LL,
                Some(low_level_keyboard_proc),
                None,
                0,
            );

            if let Ok(hhook) = hook {
                let mut msg = MSG::default();
                while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                let _ = windows::Win32::UI::WindowsAndMessaging::UnhookWindowsHookEx(hhook);
            }
        }
    });
}

#[cfg(not(windows))]
pub fn start_hook(_app_handle: AppHandle) {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_three_esc_within_1200ms_triggers() {
        let mut tracker = EscTracker::new();
        let base = Instant::now();

        assert!(!tracker.process_key(0x1B, false, base));
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(300)));
        assert!(tracker.process_key(0x1B, false, base + Duration::from_millis(700)));
    }

    #[test]
    fn test_three_esc_exceeding_1200ms_does_not_trigger() {
        let mut tracker = EscTracker::new();
        let base = Instant::now();

        assert!(!tracker.process_key(0x1B, false, base));
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(700)));
        // 1300ms elapsed since first -> rolling window removes first press
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(1300)));
    }

    #[test]
    fn test_injected_esc_ignored() {
        let mut tracker = EscTracker::new();
        let base = Instant::now();

        assert!(!tracker.process_key(0x1B, true, base));
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(200)));
        assert!(!tracker.process_key(0x1B, true, base + Duration::from_millis(400)));
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(600)));
        // Only 2 real presses recorded
        assert_eq!(tracker.presses.len(), 2);
    }

    #[test]
    fn test_other_keys_ignored() {
        let mut tracker = EscTracker::new();
        let base = Instant::now();

        assert!(!tracker.process_key(0x41, false, base)); // 'A'
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(100)));
        assert!(!tracker.process_key(0x0D, false, base + Duration::from_millis(200))); // Enter
        assert!(!tracker.process_key(0x1B, false, base + Duration::from_millis(300)));
        assert!(tracker.process_key(0x1B, false, base + Duration::from_millis(400)));
    }

    #[test]
    fn test_is_injected_event_flag() {
        assert!(is_injected_event(1));
        assert!(is_injected_event(0x01 | 0x10));
        assert!(!is_injected_event(0));
        assert!(!is_injected_event(0x10));
    }
}
