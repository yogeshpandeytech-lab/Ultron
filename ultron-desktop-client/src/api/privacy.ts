import { api } from "./client";
import { getPrivacySettings, savePrivacySettings, type AllowlistEntry } from "../desktop/uiScan";

export interface PrivacyLists {
  allowlist: (string | AllowlistEntry)[];
  denylist: string[];
}

// Set while a change made here has not reached the server yet.
const UNSENT_KEY = "ultron_privacy_unsent";

/** Keeps the lists on this PC at once, then stores them on the server. Throws when the server did not take them. */
export async function storePrivacyLists(lists: PrivacyLists): Promise<void> {
  savePrivacySettings(lists);
  localStorage.setItem(UNSENT_KEY, "1");
  await api.put("/owner/privacy-settings", lists);
  localStorage.removeItem(UNSENT_KEY);
}

/** Brings this PC and the server to the same lists. A change the server has not seen wins over the server's copy. */
export async function syncPrivacyLists(): Promise<PrivacyLists> {
  const local = getPrivacySettings();
  const { data } = await api.get<PrivacyLists>("/owner/privacy-settings");
  const server = { allowlist: data.allowlist ?? [], denylist: data.denylist ?? [] };
  const serverEmpty = server.allowlist.length === 0 && server.denylist.length === 0;
  const localEmpty = local.allowlist.length === 0 && local.denylist.length === 0;
  if (localStorage.getItem(UNSENT_KEY) || (serverEmpty && !localEmpty)) {
    await storePrivacyLists(local);
    return local;
  }
  savePrivacySettings(server);
  return server;
}
