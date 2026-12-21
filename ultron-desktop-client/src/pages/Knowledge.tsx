import { useCallback, useMemo, useRef, useState } from "react";
import { DEFAULT_COLLECTION, documentAction, editChunk, uploadPdf, viewCollection, type ChunkItem, type CollectionView, type DocAction } from "../api/knowledge";
import { errorMessage } from "../api/client";
import { useToast } from "../components/Toast";
import { Icon } from "../components/Icon";

interface DocGroup {
  id: string;
  chunks: ChunkItem[];
  deleted: boolean;
}

/** Knowledge & Personal Documents Page: Manages PDF ingestion, vector chunking, and document deletion. */
export function Knowledge() {
  const toast = useToast();
  const [collection, setCollection] = useState(DEFAULT_COLLECTION);
  const [view, setView] = useState<CollectionView | null>(null);
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setBusy("load");
    try {
      setView(await viewCollection(collection.trim()));
    } catch (e) {
      setView(null);
      const msg = errorMessage(e, "Could not load the collection");
      // Do not raise red error toast if collection simply has no records or is not yet initialized
      if (!msg.toLowerCase().includes("not found") && !msg.includes("404")) {
        toast.push("error", msg);
      }
    } finally {
      setBusy("");
    }
  }, [collection, toast]);

  const groups = useMemo<DocGroup[]>(() => {
    const map = new Map<string, ChunkItem[]>();
    for (const it of view?.items ?? []) {
      if (it.type !== "chunk") continue;
      map.set(it.doc_id, [...(map.get(it.doc_id) ?? []), it]);
    }
    return [...map.entries()].map(([id, chunks]) => ({ id, chunks, deleted: chunks.every((c) => c.is_deleted) }));
  }, [view]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (!/\.pdf$/i.test(file.name)) return toast.push("error", "Only PDF files are supported");
    setBusy("upload");
    try {
      const doc = await uploadPdf(file);
      toast.push("ok", `${doc.name}: ${doc.chunk_count} chunks (${doc.state})`);
      await load();
    } catch (e) {
      toast.push("error", errorMessage(e, "Upload failed"));
    } finally {
      setBusy("");
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const act = async (id: string, action: DocAction) => {
    if (action === "permanent" && !window.confirm("Permanently delete this document? This cannot be undone.")) return;
    setBusy(id);
    try {
      await documentAction(id, action);
      toast.push("ok", `Document ${action} requested`);
      await load();
    } catch (e) {
      toast.push("error", errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const save = async () => {
    if (!editing) return;
    setBusy("edit");
    try {
      await editChunk(editing.id, editing.text);
      toast.push("ok", "Chunk updated");
      setEditing(null);
      await load();
    } catch (e) {
      toast.push("error", errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  return (
    <section className="page">
      <header className="page-head">
        <h2>My Files</h2>
      </header>

      <div className="card">
        <h3>Add a PDF</h3>
        <p className="muted small">The file is split into chunks and indexed so the chatbot can answer from it.</p>
        <div className="row">
          <input ref={fileRef} type="file" accept="application/pdf" onChange={(e) => void upload(e.target.files?.[0])} disabled={busy === "upload"} />
          {busy === "upload" && <span className="muted">Processing... this can take a while</span>}
        </div>
      </div>

      <div className="card">
        <div className="row wrap">
          <input value={collection} onChange={(e) => setCollection(e.target.value)} placeholder="Collection name" />
          <button title="Show the documents stored in this collection" className="primary" onClick={() => void load()} disabled={busy === "load" || !collection.trim()}>
            <Icon name="eye" /> {busy === "load" ? "Loading..." : "View documents"}
          </button>
        </div>
        {view && <p className="muted small">{view.total_items} items in {view.collection_name}, {groups.length} documents</p>}

        {view && groups.length === 0 && (
          <div className="empty-card" style={{ padding: "32px 16px", marginTop: "16px" }}>
            <Icon name="book" size={32} />
            <p style={{ marginTop: "8px", fontWeight: 600 }}>No documents found in this collection.</p>
            <p className="small muted">Upload a PDF above to extract text chunks and index them for conversational retrieval.</p>
          </div>
        )}

        {groups.map((g) => (
          <div key={g.id} className={`doc ${g.deleted ? "deleted" : ""}`}>
            <div className="row between">
              <button title="Show or hide the text pieces of this document" className="link" onClick={() => setOpen(open === g.id ? null : g.id)}>
                {g.id} <span className="muted">({g.chunks.length} chunks{g.deleted ? ", deleted" : ""})</span>
              </button>
              <div className="row">
                {g.deleted ? (
                  <button title="Bring this deleted document back" className="ghost" disabled={busy === g.id} onClick={() => void act(g.id, "restore")}>Restore</button>
                ) : (
                  <button title="Hide this document from ULTRON. It can be restored" className="ghost" disabled={busy === g.id} onClick={() => void act(g.id, "delete")}>Delete</button>
                )}
                <button title="Try to process this document again" className="ghost" disabled={busy === g.id} onClick={() => void act(g.id, "retry")}><Icon name="refresh" size={14} /> Retry</button>
                <button title="Delete this document for good" className="ghost danger-btn" disabled={busy === g.id} onClick={() => void act(g.id, "permanent")}><Icon name="trash" size={14} /></button>
              </div>
            </div>
            {open === g.id &&
              g.chunks.map((c) => (
                <div key={c.chunk_id} className="chunk">
                  <div className="row between small muted">
                    <span>#{c.chunk_serial_no} · pages {c.page_start}-{c.page_end} · {c.word_count} words</span>
                    <button title="Change the text of this piece" className="link" onClick={() => setEditing({ id: c.chunk_id ?? "", text: c.text ?? "" })}>Edit</button>
                  </div>
                  <p>{c.text}</p>
                </div>
              ))}
          </div>
        ))}
      </div>

      {editing && (
        <div className="modal" onClick={() => setEditing(null)}>
          <div className="card modal-body" onClick={(e) => e.stopPropagation()}>
            <h3>Edit chunk</h3>
            <textarea rows={10} value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} />
            <div className="row">
              <button title="Save the changed text" className="primary" onClick={() => void save()} disabled={busy === "edit" || !editing.text.trim()}>Save</button>
              <button title="Close without saving" className="ghost" onClick={() => setEditing(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
