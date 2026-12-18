import { api } from "./client";

export interface ContactDateItem {
  id?: number;
  contact_id?: number;
  date_type: string;
  date_value: string;
  label?: string | null;
  reminder_days_before: number;
}

export interface ContactItem {
  id: number;
  user_id: number;
  name: string;
  relationship?: string | null;
  primary_email?: string | null;
  phone?: string | null;
  notes?: string | null;
  notes_locked?: boolean;
  last_contact_date?: string | null;
  created_at: string;
  updated_at: string;
  dates: ContactDateItem[];
  masked_items?: string[];
  masking_summary?: string | null;
}

export interface UpcomingDateItem {
  contact_id: number;
  contact_name: string;
  relationship?: string | null;
  primary_email?: string | null;
  phone?: string | null;
  has_email?: boolean;
  has_phone?: boolean;
  date_type: string;
  date_value: string;
  event_date: string;
  label?: string | null;
  days_until: number;
}

export interface SendGreetingPayload {
  channel: "email" | "whatsapp" | "teams";
  date_type: string;
  subject?: string;
  message?: string;
}

export interface SendGreetingResponse {
  ok: boolean;
  sent: boolean;
  channel: string;
  provider?: string | null;
  contact_id: number;
  to_masked?: string | null;
  subject?: string | null;
  requires_desktop_automation: boolean;
  recommended_task?: string | null;
  summary?: string | null;
  error?: string | null;
}

export interface ContactCreatePayload {
  name: string;
  relationship?: string | null;
  primary_email?: string | null;
  phone?: string | null;
  notes?: string | null;
  last_contact_date?: string | null;
  dates?: {
    date_type: string;
    date_value: string;
    label?: string | null;
    reminder_days_before?: number;
  }[];
}

export interface ContactUpdatePayload {
  name?: string | null;
  relationship?: string | null;
  primary_email?: string | null;
  phone?: string | null;
  notes?: string | null;
  last_contact_date?: string | null;
  dates?: {
    date_type: string;
    date_value: string;
    label?: string | null;
    reminder_days_before?: number;
  }[];
}

export interface VaultStatusResponse {
  owner_configured: boolean;
  is_unlocked: boolean;
  idle_timeout_seconds: number;
}

export async function listContacts(query?: string): Promise<ContactItem[]> {
  const params: Record<string, string> = {};
  if (query) params.query = query;
  const res = await api.get<ContactItem[]>("/contacts", { params });
  return Array.isArray(res.data) ? res.data : [];
}

export async function getUpcomingDates(days = 14): Promise<UpcomingDateItem[]> {
  const res = await api.get<UpcomingDateItem[]>("/contacts/upcoming", { params: { days } });
  return Array.isArray(res.data) ? res.data : [];
}

export async function getContact(contactId: number): Promise<ContactItem> {
  const res = await api.get<ContactItem>(`/contacts/${contactId}`);
  return res.data;
}

export async function createContact(payload: ContactCreatePayload): Promise<ContactItem> {
  const res = await api.post<ContactItem>("/contacts", payload);
  return res.data;
}

export async function updateContact(contactId: number, payload: ContactUpdatePayload): Promise<ContactItem> {
  const res = await api.put<ContactItem>(`/contacts/${contactId}`, payload);
  return res.data;
}

export async function deleteContact(contactId: number): Promise<{ success: boolean }> {
  const res = await api.delete<{ success: boolean }>(`/contacts/${contactId}`);
  return res.data;
}

export async function addContactDate(
  contactId: number,
  payload: { date_type: string; date_value: string; label?: string | null; reminder_days_before?: number }
): Promise<ContactDateItem> {
  const res = await api.post<ContactDateItem>(`/contacts/${contactId}/dates`, payload);
  return res.data;
}

export async function deleteContactDate(contactId: number, dateId: number): Promise<{ success: boolean }> {
  const res = await api.delete<{ success: boolean }>(`/contacts/${contactId}/dates/${dateId}`);
  return res.data;
}

export async function sendContactGreeting(
  contactId: number,
  payload: SendGreetingPayload
): Promise<SendGreetingResponse> {
  const res = await api.post<SendGreetingResponse>(`/contacts/${contactId}/send-greeting`, payload);
  return res.data;
}

export async function getVaultStatus(): Promise<VaultStatusResponse> {
  const res = await api.get<VaultStatusResponse>("/owner/status");
  return res.data;
}

export async function unlockVault(passphrase: string): Promise<{ success: boolean; is_unlocked: boolean }> {
  const res = await api.post<{ success: boolean; is_unlocked: boolean }>("/owner/unlock", { passphrase });
  return res.data;
}

export async function lockVault(): Promise<{ success: boolean; is_unlocked: boolean }> {
  const res = await api.post<{ success: boolean; is_unlocked: boolean }>("/owner/lock");
  return res.data;
}

