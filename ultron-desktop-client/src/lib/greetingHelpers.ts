import type { UpcomingDateItem } from "../api/contacts";

export interface GreetingTarget {
  contact_id: number;
  contact_name: string;
  relationship?: string | null;
  primary_email?: string | null;
  phone?: string | null;
  has_email?: boolean;
  has_phone?: boolean;
  date_type: string;
  event_date?: string;
}

export function fromUpcomingDate(u: UpcomingDateItem): GreetingTarget {
  return {
    contact_id: u.contact_id,
    contact_name: u.contact_name,
    relationship: u.relationship,
    primary_email: u.primary_email,
    phone: u.phone,
    has_email: u.has_email ?? Boolean(u.primary_email),
    has_phone: u.has_phone ?? Boolean(u.phone),
    date_type: u.date_type,
    event_date: u.event_date,
  };
}

export function defaultGreetingSubject(name: string, dateType: string): string {
  const dt = (dateType || "birthday").toLowerCase();
  if (dt === "anniversary") return `Happy Anniversary, ${name}!`;
  if (dt === "custom") return `Warm Wishes, ${name}!`;
  return `Happy Birthday, ${name}!`;
}

export function defaultGreetingBody(name: string, dateType: string): string {
  const dt = (dateType || "birthday").toLowerCase();
  if (dt === "anniversary") {
    return `Happy anniversary ${name}! May your journey together continue to be filled with love, adventure, and beautiful memories.`;
  }
  if (dt === "custom") {
    return `Hi ${name}, wishing you a wonderful day ahead!`;
  }
  return `Happy birthday ${name}! Wishing you a wonderful day filled with joy, laughter, and all your favorite things.`;
}

export function defaultGreetingChannel(target: Pick<GreetingTarget, "has_email" | "primary_email">): "email" | "whatsapp" {
  return target.has_email || target.primary_email ? "email" : "whatsapp";
}
