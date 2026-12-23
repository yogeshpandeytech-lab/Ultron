import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import {
  listContacts,
  getUpcomingDates,
  createContact,
  updateContact,
  deleteContact,
  getVaultStatus,
  lockVault,
  type ContactItem,
  type UpcomingDateItem,
  type ContactDateItem,
} from "../api/contacts";
import { errorMessage } from "../api/client";
import { useToast } from "../components/Toast";
import { Icon } from "../components/Icon";
import { StatusPill } from "../components/StatusPill";
import { VaultUnlockModal } from "../components/VaultUnlockModal";
import { GreetingModal, fromUpcomingDate, type GreetingTarget } from "../components/GreetingModal";

const RELATIONSHIP_OPTIONS = [
  "Family",
  "Friend",
  "Colleague",
  "Doctor",
  "Service",
  "Other",
];

/** Contacts & Calendar Dates: Encrypted personal directory, birthday reminders, and memory vault toggle. */
export function Contacts() {
  const toast = useToast();
  const [contacts, setContacts] = useState<ContactItem[]>([]);
  const [upcoming, setUpcoming] = useState<UpcomingDateItem[]>([]);
  const [loading, setLoading] = useState(true);
  // A clicked toast can open "/contacts?search=<name>".
  const [searchParams] = useSearchParams();
  const [search, setSearch] = useState(() => searchParams.get("search") ?? "");
  useEffect(() => {
    const wanted = searchParams.get("search");
    if (wanted !== null) setSearch(wanted);
  }, [searchParams]);
  const [tab, setTab] = useState<"contacts" | "upcoming">("contacts");

  // Vault state
  const [isUnlocked, setIsUnlocked] = useState(false);
  const [unlockModalOpen, setUnlockModalOpen] = useState(false);

  // Modal states
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingContact, setEditingContact] = useState<ContactItem | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<number | null>(null);
  const [greetingTarget, setGreetingTarget] = useState<GreetingTarget | null>(null);

  // Form state
  const [formName, setFormName] = useState("");
  const [formRel, setFormRel] = useState("Friend");
  const [formCustomRel, setFormCustomRel] = useState("");
  const [formEmail, setFormEmail] = useState("");
  const [formPhone, setFormPhone] = useState("");
  const [formLastContact, setFormLastContact] = useState("");
  const [formNotes, setFormNotes] = useState("");
  const [formDates, setFormDates] = useState<
    { date_type: string; date_value: string; label: string; reminder_days_before: number }[]
  >([]);
  const [submitting, setSubmitting] = useState(false);

  const loadVaultStatus = useCallback(async () => {
    try {
      const st = await getVaultStatus();
      setIsUnlocked(st.is_unlocked);
    } catch {
      // Backend may be offline or in mock
    }
  }, []);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [cList, uList] = await Promise.all([
        listContacts(search.trim() || undefined),
        getUpcomingDates(14),
      ]);
      setContacts(cList);
      setUpcoming(uList);
    } catch (e: unknown) {
      toast.push("error", errorMessage(e, "Failed to load contacts"));
    } finally {
      setLoading(false);
    }
  }, [search, toast]);

  useEffect(() => {
    void loadVaultStatus();
    void loadData();
  }, [loadVaultStatus, loadData]);

  // Listen to vault state events
  useEffect(() => {
    const handleLocked = () => {
      setIsUnlocked(false);
      setUnlockModalOpen(true);
    };
    const handleStateChange = (e: Event) => {
      const custom = e as CustomEvent<{ is_unlocked?: boolean }>;
      const unlocked = custom.detail?.is_unlocked ?? false;
      setIsUnlocked(unlocked);
      void loadData();
    };
    window.addEventListener("vault-locked", handleLocked);
    window.addEventListener("vault-state-changed", handleStateChange);
    return () => {
      window.removeEventListener("vault-locked", handleLocked);
      window.removeEventListener("vault-state-changed", handleStateChange);
    };
  }, [loadData]);

  const handleLockVault = async () => {
    try {
      await lockVault();
      setIsUnlocked(false);
      window.dispatchEvent(new CustomEvent("vault-state-changed", { detail: { is_unlocked: false } }));
      toast.push("ok", "Vault locked");
      await loadData();
    } catch (e: unknown) {
      toast.push("error", errorMessage(e, "Failed to lock vault"));
    }
  };

  const openAddModal = () => {
    setEditingContact(null);
    setFormName("");
    setFormRel("Friend");
    setFormCustomRel("");
    setFormEmail("");
    setFormPhone("");
    setFormLastContact("");
    setFormNotes("");
    setFormDates([]);
    setEditModalOpen(true);
  };

  const openEditModal = (c: ContactItem) => {
    setEditingContact(c);
    setFormName(c.name);
    if (c.relationship && RELATIONSHIP_OPTIONS.includes(c.relationship)) {
      setFormRel(c.relationship);
      setFormCustomRel("");
    } else {
      setFormRel("Other");
      setFormCustomRel(c.relationship || "");
    }
    setFormEmail(c.primary_email || "");
    setFormPhone(c.phone || "");
    setFormLastContact(c.last_contact_date ? c.last_contact_date.split("T")[0] : "");
    setFormNotes(c.notes || "");
    setFormDates(
      (c.dates || []).map((d) => ({
        date_type: d.date_type,
        date_value: typeof d.date_value === "string" ? d.date_value.split("T")[0] : "",
        label: d.label || "",
        reminder_days_before: d.reminder_days_before || 7,
      }))
    );
    setEditModalOpen(true);
  };

  const handleSaveContact = async (e: FormEvent) => {
    e.preventDefault();
    if (!formName.trim()) return;
    setSubmitting(true);
    const finalRel = formRel === "Other" ? (formCustomRel.trim() || "Other") : formRel;

    try {
      if (editingContact) {
        await updateContact(editingContact.id, {
          name: formName.trim(),
          relationship: finalRel,
          primary_email: formEmail.trim() || null,
          phone: formPhone.trim() || null,
          notes: formNotes || null,
          last_contact_date: formLastContact || null,
          dates: formDates.filter((d) => d.date_value),
        });
        toast.push("ok", "Contact updated");
      } else {
        await createContact({
          name: formName.trim(),
          relationship: finalRel,
          primary_email: formEmail.trim() || null,
          phone: formPhone.trim() || null,
          notes: formNotes.trim() ? formNotes : null,
          last_contact_date: formLastContact || null,
          dates: formDates.filter((d) => d.date_value),
        });
        toast.push("ok", "Contact created");
      }
      setEditModalOpen(false);
      await loadData();
    } catch (err: unknown) {
      toast.push("error", errorMessage(err, "Failed to save contact"));
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteContact = async (id: number) => {
    try {
      await deleteContact(id);
      toast.push("ok", "Contact deleted");
      setDeleteConfirmId(null);
      await loadData();
    } catch (e: unknown) {
      toast.push("error", errorMessage(e, "Failed to delete contact"));
    }
  };

  const addDateRow = () => {
    setFormDates([
      ...formDates,
      { date_type: "birthday", date_value: "", label: "", reminder_days_before: 7 },
    ]);
  };

  const removeDateRow = (index: number) => {
    setFormDates(formDates.filter((_, i) => i !== index));
  };

  const updateDateRow = (index: number, field: string, val: string | number) => {
    setFormDates(
      formDates.map((item, i) => (i === index ? { ...item, [field]: val } : item))
    );
  };

  const filteredContacts = contacts.filter((c) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      c.name.toLowerCase().includes(q) ||
      (c.phone && c.phone.toLowerCase().includes(q)) ||
      (c.primary_email && c.primary_email.toLowerCase().includes(q)) ||
      (c.relationship && c.relationship.toLowerCase().includes(q))
    );
  });

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h2>Personal Contacts</h2>
          <p className="muted small">
            Secure, client-side encrypted notes with zero-PII storage.
          </p>
        </div>
        <div className="row gap">
          <div
            className="vault-pill"
            onClick={() => {
              if (isUnlocked) {
                void handleLockVault();
              } else {
                setUnlockModalOpen(true);
              }
            }}
            title={isUnlocked ? "Click to lock vault" : "Click to unlock vault"}
          >
            <StatusPill
              label={isUnlocked ? "Vault Unlocked" : "Vault Locked"}
              tone={isUnlocked ? "ok" : "warn"}
            />
          </div>
          <button title="Add a new person" className="primary" onClick={openAddModal}>
            + Add Contact
          </button>
        </div>
      </header>

      <div className="tabs">
        <button title="Show everyone in your contacts"
          className={tab === "contacts" ? "active" : ""}
          onClick={() => setTab("contacts")}
        >
          All Contacts ({contacts.length})
        </button>
        <button title="Show birthdays and other dates that are coming up"
          className={tab === "upcoming" ? "active" : ""}
          onClick={() => setTab("upcoming")}
        >
          Upcoming Events ({upcoming.length})
        </button>
      </div>

      {tab === "contacts" && (
        <>
          <div className="row between mb-4">
            <input
              type="text"
              placeholder="Search contacts by name, email, phone, relationship..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ maxWidth: 420 }}
            />
          </div>

          {loading ? (
            <p className="muted">Loading contacts...</p>
          ) : filteredContacts.length === 0 ? (
            <div className="card empty-card">
              <p>No contacts found.</p>
              <button title="Add your first person" className="primary" onClick={openAddModal} style={{ marginTop: 8 }}>
                Create First Contact
              </button>
            </div>
          ) : (
            <div className="contact-grid">
              {filteredContacts.map((c) => (
                <div key={c.id} className="card contact-card">
                  <div>
                    <div className="row between">
                      <h3 style={{ margin: 0 }}>{c.name}</h3>
                      {c.relationship && (
                        <span className="badge badge-snapped">{c.relationship}</span>
                      )}
                    </div>
                    <div className="muted small" style={{ marginTop: 6 }}>
                      {c.primary_email && <div>✉ {c.primary_email}</div>}
                      {c.phone && <div>📞 {c.phone}</div>}
                      {c.last_contact_date && (
                        <div>🕒 Last contact: {c.last_contact_date.split("T")[0]}</div>
                      )}
                    </div>

                    {c.dates && c.dates.length > 0 && (
                      <div className="contact-dates">
                        {c.dates.map((d: ContactDateItem, idx: number) => (
                          <span
                            key={idx}
                            className={`date-tag ${d.date_type === "birthday" ? "birthday" : d.date_type === "anniversary" ? "anniversary" : ""}`}
                          >
                            {d.date_type === "birthday"
                              ? "🎂 Birthday"
                              : d.date_type === "anniversary"
                              ? "💍 Anniversary"
                              : `📅 ${d.label || "Date"}`}
                            : {d.date_value ? d.date_value.split("T")[0] : ""}
                          </span>
                        ))}
                      </div>
                    )}

                    <div style={{ marginTop: 12 }}>
                      {c.notes_locked ? (
                        <div
                          className="notes-locked-banner"
                          onClick={() => setUnlockModalOpen(true)}
                          title="Click to unlock vault"
                        >
                          <Icon name="lock" size={14} />
                          <span>Unlock vault to view/edit notes</span>
                        </div>
                      ) : (
                        c.notes && (
                          <p
                            className="small"
                            style={{
                              whiteSpace: "pre-wrap",
                              background: "var(--bg2)",
                              padding: "8px 10px",
                              borderRadius: 8,
                              marginTop: 6,
                            }}
                          >
                            {c.notes}
                          </p>
                        )
                      )}
                    </div>
                  </div>

                  <div className="row end gap" style={{ borderTop: "1px solid var(--line)", paddingTop: 8 }}>
                    {(c.primary_email || c.phone) && (
                      <button
                        className="ghost mini"
                        onClick={() =>
                          setGreetingTarget({
                            contact_id: c.id,
                            contact_name: c.name,
                            relationship: c.relationship,
                            primary_email: c.primary_email,
                            phone: c.phone,
                            has_email: Boolean(c.primary_email),
                            has_phone: Boolean(c.phone),
                            date_type: c.dates?.[0]?.date_type || "birthday",
                          })
                        }
                        title="Send greeting via Email or WhatsApp"
                      >
                        💌 Greet
                      </button>
                    )}
                    <button title="Change this person's details" className="ghost mini" onClick={() => openEditModal(c)}>
                      Edit
                    </button>
                    <button title="Delete this person. You are asked to confirm first"
                      className="danger-btn ghost mini"
                      onClick={() => setDeleteConfirmId(c.id)}
                    >
                      Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {tab === "upcoming" && (
        <div className="card">
          <h3>
            <Icon name="bolt" /> Upcoming Birthdays &amp; Anniversaries (Next 14 Days)
          </h3>
          {upcoming.length === 0 ? (
            <p className="muted small" style={{ marginTop: 12 }}>
              No birthdays or anniversaries in the next 14 days.
            </p>
          ) : (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table>
                <thead>
                  <tr>
                    <th>Contact</th>
                    <th>Relationship</th>
                    <th>Event</th>
                    <th>Date</th>
                    <th>Days Until</th>
                  </tr>
                </thead>
                <tbody>
                  {upcoming.map((u, i) => (
                    <tr key={i}>
                      <td style={{ fontWeight: 600 }}>{u.contact_name}</td>
                      <td>
                        {u.relationship ? (
                          <span className="badge badge-snapped">{u.relationship}</span>
                        ) : (
                          <span className="muted">-</span>
                        )}
                      </td>
                      <td>
                        <span
                          className={`date-tag ${u.date_type === "birthday" ? "birthday" : "anniversary"}`}
                        >
                          {u.date_type === "birthday"
                            ? "🎂 Birthday"
                            : u.date_type === "anniversary"
                            ? "💍 Anniversary"
                            : u.label || "Event"}
                        </span>
                      </td>
                      <td>{u.event_date}</td>
                      <td>
                        <div className="row" style={{ gap: 6 }}>
                          <button
                            type="button"
                            className="ghost mini"
                            onClick={() => setGreetingTarget(fromUpcomingDate(u))}
                            title="Send verified greeting"
                          >
                            💌
                          </button>
                          <StatusPill
                            label={u.days_until === 0 ? "Today!" : u.days_until === 1 ? "Tomorrow" : `In ${u.days_until} days`}
                            tone={u.days_until <= 2 ? "warn" : "ok"}
                          />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Add / Edit Contact Modal */}
      {editModalOpen && (
        <div className="modal-backdrop" onClick={() => setEditModalOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="row between">
              <h3>{editingContact ? "Edit Contact" : "Add Personal Contact"}</h3>
              <button title="Close without saving" className="ghost icon-btn" onClick={() => setEditModalOpen(false)}>
                <Icon name="x" />
              </button>
            </div>
            <form onSubmit={handleSaveContact} className="col gap" style={{ marginTop: 12 }}>
              <label className="field">
                Name *
                <input
                  type="text"
                  placeholder="Full name or nickname"
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  required
                />
              </label>

              <div className="row gap wrap">
                <label className="field" style={{ flex: 1 }}>
                  Relationship
                  <select
                    value={formRel}
                    onChange={(e) => setFormRel(e.target.value)}
                  >
                    {RELATIONSHIP_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                </label>
                {formRel === "Other" && (
                  <label className="field" style={{ flex: 1 }}>
                    Specify
                    <input
                      type="text"
                      placeholder="e.g. Mentor, Neighbor"
                      value={formCustomRel}
                      onChange={(e) => setFormCustomRel(e.target.value)}
                    />
                  </label>
                )}
              </div>

              <div className="row gap wrap">
                <label className="field" style={{ flex: 1 }}>
                  Email
                  <input
                    type="email"
                    placeholder="email@example.com"
                    value={formEmail}
                    onChange={(e) => setFormEmail(e.target.value)}
                  />
                </label>
                <label className="field" style={{ flex: 1 }}>
                  Phone
                  <input
                    type="tel"
                    placeholder="+1 555-0100"
                    value={formPhone}
                    onChange={(e) => setFormPhone(e.target.value)}
                  />
                </label>
              </div>

              <label className="field">
                Last Contact Date
                <input
                  type="date"
                  value={formLastContact}
                  onChange={(e) => setFormLastContact(e.target.value)}
                />
              </label>

              {/* Dates list editor (Add & Edit Contact) */}
              <div style={{ marginTop: 8 }}>
                <div className="row between">
                  <span className="small muted">Important Dates (Birthdays, Anniversaries)</span>
                  <button title="Add a birthday or another date for this person" type="button" className="ghost mini" onClick={addDateRow}>
                    + Add Date
                  </button>
                </div>
                <div className="dates-editor-container">
                  {formDates.map((d, idx) => (
                    <div key={idx} className="row gap wrap" style={{ marginTop: 6, background: "var(--bg2)", padding: 8, borderRadius: 8 }}>
                      <select
                        value={d.date_type}
                        onChange={(e) => updateDateRow(idx, "date_type", e.target.value)}
                        style={{ width: 120 }}
                      >
                        <option value="birthday">Birthday</option>
                        <option value="anniversary">Anniversary</option>
                        <option value="custom">Custom</option>
                      </select>
                      <input
                        type="date"
                        value={d.date_value}
                        onChange={(e) => updateDateRow(idx, "date_value", e.target.value)}
                        required
                        style={{ flex: 1 }}
                      />
                      {d.date_type === "custom" && (
                        <input
                          type="text"
                          placeholder="Label (e.g. Graduation)"
                          value={d.label}
                          onChange={(e) => updateDateRow(idx, "label", e.target.value)}
                          style={{ flex: 1 }}
                        />
                      )}
                      <input
                        type="number"
                        placeholder="Remind days"
                        title="Reminder days before"
                        value={d.reminder_days_before}
                        min={0}
                        max={365}
                        onChange={(e) => updateDateRow(idx, "reminder_days_before", parseInt(e.target.value) || 0)}
                        style={{ width: 70 }}
                      />
                      <button title="Remove this date" type="button" className="ghost mini" onClick={() => removeDateRow(idx)}>
                        ✕
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {/* Notes */}
              <label className="field" style={{ marginTop: 8 }}>
                Private Notes (AES-256-GCM Encrypted)
                {editingContact?.notes_locked && !isUnlocked ? (
                  <div
                    className="notes-locked-banner"
                    onClick={() => setUnlockModalOpen(true)}
                  >
                    <Icon name="lock" size={14} />
                    <span>Unlock vault to view or edit encrypted notes</span>
                  </div>
                ) : (
                  <textarea
                    rows={3}
                    placeholder="Personal notes, medical reminders, preferences..."
                    value={formNotes}
                    onChange={(e) => setFormNotes(e.target.value)}
                  />
                )}
              </label>

              <div className="row end gap" style={{ marginTop: 12 }}>
                <button title="Close without saving"
                  type="button"
                  className="ghost"
                  onClick={() => setEditModalOpen(false)}
                  disabled={submitting}
                >
                  Cancel
                </button>
                <button title="Save this person's details" type="submit" className="primary" disabled={submitting}>
                  {submitting ? "Saving..." : "Save Contact"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteConfirmId !== null && (
        <div className="modal-backdrop" onClick={() => setDeleteConfirmId(null)}>
          <div className="modal-card" style={{ maxWidth: 440 }} onClick={(e) => e.stopPropagation()}>
            <h3>Confirm Deletion</h3>
            <p className="muted small" style={{ margin: "12px 0 16px" }}>
              Are you sure you want to delete this contact? All associated dates will be permanently removed.
            </p>
            <div className="row end gap">
              <button title="Keep this person" className="ghost" onClick={() => setDeleteConfirmId(null)}>
                Cancel
              </button>
              <button title="Delete this person for good"
                className="btn-emergency-stop"
                style={{ padding: "6px 14px", fontSize: 13 }}
                onClick={() => void handleDeleteContact(deleteConfirmId)}
              >
                Delete Contact
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Vault Unlock Modal */}
      <VaultUnlockModal
        isOpen={unlockModalOpen}
        onClose={() => setUnlockModalOpen(false)}
        onSuccess={async () => {
          setIsUnlocked(true);
          await loadData();
        }}
      />
      <GreetingModal target={greetingTarget} onClose={() => setGreetingTarget(null)} />
    </section>
  );
}
