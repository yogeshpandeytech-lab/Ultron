import { api } from "./client";

export interface PersonaSettings {
  enabled: boolean;
  roast_level: number;
  opt_in_roast_2_3: boolean;
  primary_language: "hinglish" | "english" | "hindi";
  banter_while_working: boolean;
  owner_nickname: string;
}

export async function getPersonaSettings(): Promise<PersonaSettings> {
  const { data } = await api.get<PersonaSettings>("/owner/persona");
  return data;
}

export async function updatePersonaSettings(payload: PersonaSettings): Promise<{ status: string; settings: PersonaSettings }> {
  const { data } = await api.put<{ status: string; settings: PersonaSettings }>("/owner/persona", payload);
  return data;
}

export async function resetPersonaTone(): Promise<{ status: string; roast_level: number; message: string }> {
  const { data } = await api.post<{ status: string; roast_level: number; message: string }>("/owner/persona/reset-tone");
  return data;
}
