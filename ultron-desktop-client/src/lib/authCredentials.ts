import { isTauri, tauriInvoke } from "./tauri";

export interface RememberedLogin {
  email: string;
  password: string;
}

const DB_NAME = "ultron_auth_db";
const STORE_NAME = "credentials";

function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB is not supported"));
      return;
    }
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) db.createObjectStore(STORE_NAME);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function readBrowser(key: string): Promise<string | null> {
  try {
    const db = await openDB();
    return await new Promise((resolve, reject) => {
      const request = db.transaction(STORE_NAME, "readonly").objectStore(STORE_NAME).get(key);
      request.onsuccess = () => resolve((request.result as string) ?? null);
      request.onerror = () => reject(request.error);
    });
  } catch {
    return null;
  }
}

async function writeBrowser(key: string, value: string): Promise<void> {
  const db = await openDB();
  await new Promise<void>((resolve, reject) => {
    const request = db.transaction(STORE_NAME, "readwrite").objectStore(STORE_NAME).put(value, key);
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error);
  });
}

async function deleteBrowser(key: string): Promise<void> {
  try {
    const db = await openDB();
    await new Promise<void>((resolve, reject) => {
      const request = db.transaction(STORE_NAME, "readwrite").objectStore(STORE_NAME).delete(key);
      request.onsuccess = () => resolve();
      request.onerror = () => reject(request.error);
    });
  } catch {
    // Ignore storage cleanup failures.
  }
}

export async function getRememberedLogin(): Promise<RememberedLogin | null> {
  if (isTauri()) {
    try {
      const value = await tauriInvoke<string | null>("get_owner_login_credentials");
      if (!value) return null;
      const newline = value.indexOf("\n");
      if (newline < 1) return null;
      return { email: value.slice(0, newline), password: value.slice(newline + 1) };
    } catch {
      return null;
    }
  }
  const value = await readBrowser("owner_login");
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Partial<RememberedLogin>;
    return parsed.email && parsed.password ? { email: parsed.email, password: parsed.password } : null;
  } catch {
    return null;
  }
}

export async function rememberLogin(email: string, password: string): Promise<void> {
  if (isTauri()) {
    await tauriInvoke("set_owner_login_credentials", { email, password });
    return;
  }
  await writeBrowser("owner_login", JSON.stringify({ email, password }));
}

export async function forgetRememberedLogin(): Promise<void> {
  if (isTauri()) {
    await tauriInvoke("clear_owner_login_credentials");
    return;
  }
  await deleteBrowser("owner_login");
}
