// src-tauri/src/commands/credentials.rs
//! Windows Credential Manager native implementation via Advapi32.
//! Stores and retrieves device secrets at the operating system level
//! (tied to the Windows user account and protected by DPAPI).
//!
//! Enforces fixed target prefix "NEXUS/device-secret/<device_id>" to prevent
//! caller-chosen arbitrary credential targets.

use std::ffi::c_void;
use std::os::windows::ffi::OsStrExt;

#[repr(C)]
struct CREDENTIALW {
    flags: u32,
    cred_type: u32,
    target_name: *mut u16,
    comment: *mut u16,
    last_written: [u32; 2],
    credential_blob_size: u32,
    credential_blob: *mut u8,
    persist: u32,
    attribute_count: u32,
    attributes: *mut c_void,
    target_alias: *mut u16,
    user_name: *mut u16,
}

const CRED_TYPE_GENERIC: u32 = 1;
const CRED_PERSIST_LOCAL_MACHINE: u32 = 2;
const ERROR_NOT_FOUND: u32 = 1168;

const TARGET_PREFIX: &str = "NEXUS/device-secret/";
const LOCAL_DEVICE_ID_TARGET: &str = "NEXUS/local-identity/__device_id__";
const OWNER_LOGIN_TARGET: &str = "ULTRON/owner-login";

#[link(name = "advapi32")]
extern "system" {
    fn CredWriteW(credential: *const CREDENTIALW, flags: u32) -> i32;
    fn CredReadW(target_name: *const u16, cred_type: u32, flags: u32, credential: *mut *mut CREDENTIALW) -> i32;
    fn CredDeleteW(target_name: *const u16, cred_type: u32, flags: u32) -> i32;
    fn CredFree(buffer: *mut c_void);
}

#[link(name = "kernel32")]
extern "system" {
    fn GetLastError() -> u32;
}

fn to_wide(s: &str) -> Vec<u16> {
    std::ffi::OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

/// Validates device_id and enforces fixed target prefix "NEXUS/device-secret/<device_id>".
/// Rejects caller-chosen credential names, path traversal, slashes, and control characters.
pub fn validate_and_build_target_name(device_id: &str) -> Result<Vec<u16>, String> {
    let trimmed = device_id.trim();
    if trimmed.is_empty() {
        return Err("device_id cannot be empty".to_string());
    }
    if trimmed.starts_with("__") {
        return Err("device_id cannot start with '__' reserved prefix".to_string());
    }
    if trimmed.len() > 128 {
        return Err("device_id exceeds maximum allowed length of 128 characters".to_string());
    }
    // Only allow alphanumeric characters, underscores, dashes, and periods.
    // Explicitly disallows slashes, backslashes, colons, or traversal sequences.
    if !trimmed.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-' || c == '.') {
        return Err("Invalid device_id: only alphanumeric, dash, underscore, and dot allowed".to_string());
    }
    if trimmed.contains("..") {
        return Err("Invalid device_id: relative path traversal not permitted".to_string());
    }

    Ok(to_wide(&format!("{}{}", TARGET_PREFIX, trimmed)))
}

#[tauri::command]
pub fn set_device_secret(device_id: String, secret: String) -> Result<(), String> {
    if secret.is_empty() {
        return Err("device_secret cannot be empty".to_string());
    }
    if secret.len() > 4096 {
        return Err("device_secret exceeds maximum allowed length of 4096 bytes".to_string());
    }

    let mut target = validate_and_build_target_name(&device_id)?;
    let mut user = to_wide("nexus_device");
    let mut blob = secret.into_bytes();

    let cred = CREDENTIALW {
        flags: 0,
        cred_type: CRED_TYPE_GENERIC,
        target_name: target.as_mut_ptr(),
        comment: std::ptr::null_mut(),
        last_written: [0, 0],
        credential_blob_size: blob.len() as u32,
        credential_blob: blob.as_mut_ptr(),
        persist: CRED_PERSIST_LOCAL_MACHINE,
        attribute_count: 0,
        attributes: std::ptr::null_mut(),
        target_alias: std::ptr::null_mut(),
        user_name: user.as_mut_ptr(),
    };

    // SAFETY: CredWriteW writes a CREDENTIALW structure into the Windows Credential Manager.
    // All pointers (target_name, credential_blob, user_name) point to valid buffers with null-terminators
    // or known byte lengths that outlive the synchronous FFI call.
    let ok = unsafe { CredWriteW(&cred, 0) };
    if ok != 0 {
        Ok(())
    } else {
        // SAFETY: GetLastError retrieves the Win32 error code from the calling thread immediately after CredWriteW failure.
        let err = unsafe { GetLastError() };
        Err(format!("CredWriteW failed with code {}", err))
    }
}

#[tauri::command]
pub fn get_device_secret(device_id: String) -> Result<Option<String>, String> {
    let target = validate_and_build_target_name(&device_id)?;
    let mut cred_ptr: *mut CREDENTIALW = std::ptr::null_mut();

    // SAFETY: CredReadW queries Windows Credential Manager for a generic credential matching target.
    // On success, Windows allocates a buffer pointed to by cred_ptr which must be freed via CredFree.
    let ok = unsafe { CredReadW(target.as_ptr(), CRED_TYPE_GENERIC, 0, &mut cred_ptr) };
    if ok != 0 && !cred_ptr.is_null() {
        // SAFETY: Dereferencing cred_ptr is valid because CredReadW returned non-zero and non-null.
        let cred = unsafe { &*cred_ptr };
        // SAFETY: credential_blob points to credential_blob_size bytes allocated by Windows Credential Manager.
        let slice = unsafe { std::slice::from_raw_parts(cred.credential_blob, cred.credential_blob_size as usize) };
        let secret = String::from_utf8_lossy(slice).to_string();
        // SAFETY: Free the buffer allocated by CredReadW to prevent memory leaks.
        unsafe { CredFree(cred_ptr as *mut c_void) };
        Ok(Some(secret))
    } else {
        // SAFETY: GetLastError retrieves the Win32 error code on the current thread.
        let err = unsafe { GetLastError() };
        if err == ERROR_NOT_FOUND {
            Ok(None)
        } else {
            Err(format!("CredReadW failed with code {}", err))
        }
    }
}

#[tauri::command]
pub fn delete_device_secret(device_id: String) -> Result<(), String> {
    let target = validate_and_build_target_name(&device_id)?;

    // SAFETY: CredDeleteW deletes the credential entry named by target from Windows Credential Manager.
    let ok = unsafe { CredDeleteW(target.as_ptr(), CRED_TYPE_GENERIC, 0) };
    if ok != 0 {
        Ok(())
    } else {
        // SAFETY: GetLastError retrieves the Win32 error code on the current thread.
        let err = unsafe { GetLastError() };
        if err == ERROR_NOT_FOUND {
            Ok(())
        } else {
            Err(format!("CredDeleteW failed with code {}", err))
        }
    }
}

#[tauri::command]
pub fn get_local_device_id() -> Result<Option<String>, String> {
    let target = to_wide(LOCAL_DEVICE_ID_TARGET);
    let mut cred_ptr: *mut CREDENTIALW = std::ptr::null_mut();

    // SAFETY: Query Windows Credential Manager for the fixed local device ID target.
    let ok = unsafe { CredReadW(target.as_ptr(), CRED_TYPE_GENERIC, 0, &mut cred_ptr) };
    if ok != 0 && !cred_ptr.is_null() {
        // SAFETY: Dereference allocated credential buffer and free it via CredFree.
        let cred = unsafe { &*cred_ptr };
        let slice = unsafe { std::slice::from_raw_parts(cred.credential_blob, cred.credential_blob_size as usize) };
        let id = String::from_utf8_lossy(slice).to_string();
        unsafe { CredFree(cred_ptr as *mut c_void) };
        Ok(Some(id))
    } else {
        let err = unsafe { GetLastError() };
        if err == ERROR_NOT_FOUND {
            Ok(None)
        } else {
            Err(format!("CredReadW failed with code {}", err))
        }
    }
}

#[tauri::command]
pub fn set_local_device_id(device_id: String) -> Result<(), String> {
    if device_id.trim().is_empty() {
        return Err("local device_id cannot be empty".to_string());
    }
    let mut target = to_wide(LOCAL_DEVICE_ID_TARGET);
    let mut user = to_wide("nexus_device");
    let mut blob = device_id.into_bytes();

    let cred = CREDENTIALW {
        flags: 0,
        cred_type: CRED_TYPE_GENERIC,
        target_name: target.as_mut_ptr(),
        comment: std::ptr::null_mut(),
        last_written: [0, 0],
        credential_blob_size: blob.len() as u32,
        credential_blob: blob.as_mut_ptr(),
        persist: CRED_PERSIST_LOCAL_MACHINE,
        attribute_count: 0,
        attributes: std::ptr::null_mut(),
        target_alias: std::ptr::null_mut(),
        user_name: user.as_mut_ptr(),
    };

    // SAFETY: CredWriteW persists the local device ID under fixed LOCAL_DEVICE_ID_TARGET.
    let ok = unsafe { CredWriteW(&cred, 0) };
    if ok != 0 {
        Ok(())
    } else {
        let err = unsafe { GetLastError() };
        Err(format!("CredWriteW failed with code {}", err))
    }
}

#[tauri::command]
pub fn set_owner_login_credentials(email: String, password: String) -> Result<(), String> {
    let email = email.trim();
    if email.is_empty() || password.is_empty() {
        return Err("email and password are required".to_string());
    }
    if email.len() > 320 || password.len() > 4096 {
        return Err("owner login credentials exceed storage limits".to_string());
    }

    let mut target = to_wide(OWNER_LOGIN_TARGET);
    let mut user = to_wide("ultron_owner");
    let blob = format!("{}\n{}", email, password);
    let mut blob = blob.into_bytes();
    let cred = CREDENTIALW {
        flags: 0,
        cred_type: CRED_TYPE_GENERIC,
        target_name: target.as_mut_ptr(),
        comment: std::ptr::null_mut(),
        last_written: [0, 0],
        credential_blob_size: blob.len() as u32,
        credential_blob: blob.as_mut_ptr(),
        persist: CRED_PERSIST_LOCAL_MACHINE,
        attribute_count: 0,
        attributes: std::ptr::null_mut(),
        target_alias: std::ptr::null_mut(),
        user_name: user.as_mut_ptr(),
    };

    let ok = unsafe { CredWriteW(&cred, 0) };
    if ok != 0 {
        Ok(())
    } else {
        let err = unsafe { GetLastError() };
        Err(format!("CredWriteW failed with code {}", err))
    }
}

#[tauri::command]
pub fn get_owner_login_credentials() -> Result<Option<String>, String> {
    let target = to_wide(OWNER_LOGIN_TARGET);
    let mut cred_ptr: *mut CREDENTIALW = std::ptr::null_mut();
    let ok = unsafe { CredReadW(target.as_ptr(), CRED_TYPE_GENERIC, 0, &mut cred_ptr) };
    if ok != 0 && !cred_ptr.is_null() {
        let cred = unsafe { &*cred_ptr };
        let slice = unsafe { std::slice::from_raw_parts(cred.credential_blob, cred.credential_blob_size as usize) };
        let value = String::from_utf8_lossy(slice).to_string();
        unsafe { CredFree(cred_ptr as *mut c_void) };
        Ok(Some(value))
    } else {
        let err = unsafe { GetLastError() };
        if err == ERROR_NOT_FOUND {
            Ok(None)
        } else {
            Err(format!("CredReadW failed with code {}", err))
        }
    }
}

#[tauri::command]
pub fn clear_owner_login_credentials() -> Result<(), String> {
    let target = to_wide(OWNER_LOGIN_TARGET);
    let ok = unsafe { CredDeleteW(target.as_ptr(), CRED_TYPE_GENERIC, 0) };
    if ok != 0 {
        Ok(())
    } else {
        let err = unsafe { GetLastError() };
        if err == ERROR_NOT_FOUND {
            Ok(())
        } else {
            Err(format!("CredDeleteW failed with code {}", err))
        }
    }
}

// ============================================================
// UNIT TESTS (cargo test)
// ============================================================
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_target_prefix_validation() {
        // Valid device IDs
        assert!(validate_and_build_target_name("win-pc-01").is_ok());
        assert!(validate_and_build_target_name("device_123.45-abc").is_ok());

        // Invalid: empty
        assert!(validate_and_build_target_name("").is_err());
        assert!(validate_and_build_target_name("   ").is_err());

        // Invalid: reserved prefix '__'
        assert!(validate_and_build_target_name("__local_device_id__").is_err());
        assert!(validate_and_build_target_name("__test_reserved").is_err());

        // Invalid: caller-chosen custom prefix or path traversal
        assert!(validate_and_build_target_name("../etc/shadow").is_err());
        assert!(validate_and_build_target_name("custom/target/name").is_err());
        assert!(validate_and_build_target_name("dev\\ice").is_err());
        assert!(validate_and_build_target_name("dev:ice").is_err());
        assert!(validate_and_build_target_name("dev ice").is_err());
    }

    #[test]
    fn test_device_secret_save_read_delete_roundtrip() {
        use std::time::{SystemTime, UNIX_EPOCH};
        let ts = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let test_device_id = format!("test-roundtrip-{}", ts);
        let test_secret = "dev_fake_secret";

        // 1. Ensure clean initial state
        let initial = get_device_secret(test_device_id.clone()).expect("get should succeed");
        assert_eq!(initial, None);

        // 2. Save secret
        set_device_secret(test_device_id.clone(), test_secret.to_string())
            .expect("set_device_secret should succeed");

        // 3. Read secret back
        let read_back = get_device_secret(test_device_id.clone())
            .expect("get_device_secret should succeed");
        assert_eq!(read_back, Some(test_secret.to_string()));

        // 4. Delete secret
        delete_device_secret(test_device_id.clone())
            .expect("delete_device_secret should succeed");

        // 5. Verify deleted
        let after_delete = get_device_secret(test_device_id.clone())
            .expect("get_device_secret after delete should succeed");
        assert_eq!(after_delete, None);
    }
}
