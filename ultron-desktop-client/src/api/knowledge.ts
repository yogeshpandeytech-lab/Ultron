import { api } from "./client";

export interface UploadedDocument {
  id: string;
  name: string;
  state: string;
  chunk_count: number;
}

export interface ChunkItem {
  type: "chunk" | "question";
  doc_id: string;
  chunk_id?: string;
  chunk_serial_no?: number;
  text?: string;
  question?: string;
  word_count?: number;
  page_start: number;
  page_end: number;
  is_deleted: boolean;
}

export interface CollectionView {
  collection_name: string;
  total_items: number;
  items: ChunkItem[];
}

export const DEFAULT_COLLECTION = "RagCollection";

export async function uploadPdf(file: File): Promise<UploadedDocument> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post<UploadedDocument>("/documents/uploadPdf", form, { timeout: 300_000 });
  return data;
}

export async function viewCollection(name: string): Promise<CollectionView> {
  const { data } = await api.get<CollectionView>(`/documents/collection/${encodeURIComponent(name)}/chunks`);
  return data;
}

export type DocAction = "delete" | "restore" | "retry" | "permanent";

export async function documentAction(docId: string, action: DocAction): Promise<void> {
  const id = encodeURIComponent(docId);
  if (action === "delete") await api.delete(`/documents/${id}`);
  else if (action === "permanent") await api.delete(`/documents/${id}/permanent`);
  else if (action === "restore") await api.post(`/documents/${id}/restore`);
  else await api.post(`/documents/${id}/retry`);
}

export async function editChunk(chunkId: string, newText: string): Promise<void> {
  await api.put(`/documents/chunks/${encodeURIComponent(chunkId)}`, { new_text: newText });
}
