import { api, unwrap } from "./client";

/** The owner's Google account (backend: app/api/v1/google.py). Tokens never come to the app. */
export interface GoogleStatus {
  client_saved: boolean;
  connected: boolean;
  email: string;
  scopes: string[];
  connected_at: number;
  /** Permissions a Google service asked for that the owner has not approved yet (Connect Google again). */
  missing_scopes: string[];
  redirect_uri?: string;
}

export async function getGoogleStatus(): Promise<GoogleStatus> {
  const { data } = await api.get("/google/status");
  return unwrap<GoogleStatus>(data);
}

/** Either the client id + secret, or the whole JSON file Google lets you download for the client. */
export async function saveGoogleClient(client: { client_id?: string; client_secret?: string; client_json?: string }): Promise<GoogleStatus> {
  const { data } = await api.post("/google/client", client);
  return unwrap<GoogleStatus>(data);
}

export async function startGoogleSignIn(): Promise<string> {
  const { data } = await api.post("/google/sign-in");
  return unwrap<{ auth_url: string }>(data).auth_url;
}

export async function googleSignOut(): Promise<GoogleStatus> {
  const { data } = await api.post("/google/sign-out");
  return unwrap<GoogleStatus>(data);
}
