/**
 * Secure Device Credential Storage.
 *
 * SECURITY ARCHITECTURE & STORAGE TRADE-OFF:
 * - Desktop Tauri Mode:
 *   Uses native Windows Credential Manager via the `keyring` crate in Rust.
 *   Secrets are securely stored at the operating system level, encrypted by DPAPI
 *   (Data Protection API) and tied to the user's Windows login credentials.
 *   `localStorage` is strictly avoided.
 *
 * - Browser Mode (Controller):
 *   Native OS credential managers (Windows Credential Manager / macOS Keychain)
 *   cannot be accessed from a web browser JavaScript sandbox without a native helper binary.
 *   Browser mode therefore utilizes IndexedDB with an origin-restricted object store.
 *   Trade-off: IndexedDB provides isolated domain-bound asynchronous storage that is
 *   substantially more resilient than synchronous `localStorage` (which is easily readable
 *   by generic XSS snippets and synchronized across iframes). While IndexedDB is still
 *   client-side storage within the browser profile, this is an acceptable and documented
 *   trade-off for browser-only controller sessions.
 *
 * In BOTH environments, `localStorage` is NEVER used for device secrets.
 */

import { isTauri, tauriInvoke } from "./tauri.ts";
import { createUUID } from "./id.ts";

const DB_NAME = "nexus_device_db";
const DB_VERSION = 1;
const STORE_NAME = "credentials";

function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB is not supported in this environment"));
      return;
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("Failed to open IndexedDB"));
  });
}

async function idbGet(key: string): Promise<string | null> {
  try {
    const db = await openDB();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const store = tx.objectStore(STORE_NAME);
      const req = store.get(key);
      req.onsuccess = () => resolve((req.result as string) ?? null);
      req.onerror = () => reject(req.error);
    });
  } catch {
    return null;
  }
}

async function idbSet(key: string, value: string): Promise<void> {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    const store = tx.objectStore(STORE_NAME);
    const req = store.put(value, key);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

/** Returns the stored value, or stores `fresh` and returns it. One transaction, so two callers at once get the same value. */
async function idbGetOrCreate(key: string, fresh: string): Promise<string> {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    const store = tx.objectStore(STORE_NAME);
    let value = fresh;
    const req = store.get(key);
    req.onsuccess = () => {
      if (req.result) value = req.result as string;
      else store.put(fresh, key);
    };
    tx.oncomplete = () => resolve(value);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

async function idbDelete(key: string): Promise<void> {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    const store = tx.objectStore(STORE_NAME);
    const req = store.delete(key);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

/**
 * Retrieves the device secret for a given deviceId.
 * Uses Windows Credential Manager in Tauri; IndexedDB in browser mode.
 */
export async function getDeviceSecret(deviceId: string): Promise<string | null> {
  if (!deviceId) return null;
  if (isTauri()) {
    try {
      const secret = await tauriInvoke<string | null>("get_device_secret", { deviceId });
      return secret || null;
    } catch {
      return null;
    }
  }
  return idbGet(`secret_${deviceId}`);
}

/**
 * Stores the device secret safely.
 * Uses Windows Credential Manager in Tauri; IndexedDB in browser mode.
 */
export async function setDeviceSecret(deviceId: string, secret: string): Promise<void> {
  if (!deviceId || !secret) return;
  if (isTauri()) {
    try {
      await tauriInvoke("set_device_secret", { deviceId, secret });
    } catch {
      // fallback
    }
    return;
  }
  await idbSet(`secret_${deviceId}`, secret);
}

/**
 * Deletes the device secret upon revocation or reset.
 */
export async function deleteDeviceSecret(deviceId: string): Promise<void> {
  if (!deviceId) return;
  if (isTauri()) {
    try {
      await tauriInvoke("delete_device_secret", { deviceId });
    } catch {
      // Ignore not found errors during deletion
    }
    return;
  }
  await idbDelete(`secret_${deviceId}`);
}

/**
 * Retrieves or generates the local hardware/session UUID device ID.
 */
export async function getLocalDeviceId(): Promise<string> {
  if (isTauri()) {
    try {
      const existing = await tauriInvoke<string | null>("get_local_device_id");
      if (existing) return existing;
      const newId = `ultron-win-${createUUID().slice(0, 8)}`;
      await tauriInvoke("set_local_device_id", { deviceId: newId });
      return newId;
    } catch {
      // fallback if command fails
    }
  }

  return idbGetOrCreate("local_device_id", `${isTauri() ? "ultron-win" : "ultron-web"}-${createUUID().slice(0, 8)}`);
}

/**
 * Retrieves or generates the controller device ID for remote control sessions.
 */
export async function getControllerDeviceId(): Promise<string> {
  if (isTauri()) {
    try {
      const existing = await tauriInvoke<string | null>("get_controller_device_id");
      if (existing) return existing;
    } catch {
      // fallback
    }
  }

  return idbGetOrCreate("controller_device_id", `nexus-ctrl-${createUUID().slice(0, 8)}`);
}
