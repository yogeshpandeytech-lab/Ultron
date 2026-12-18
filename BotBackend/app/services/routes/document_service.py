import logging
import asyncio

from app.core.exceptions import LLMGenerationError, ValidationError
from app.core.sanitizer import mask_secrets
from app.models.document import Document
from app.services.routes.retrieval_service import RetrievalService
from app.repository.memory import DocumentStore
from app.providers.chunkers.recursive import _annotate_chunks, _extract_text_with_headings, _chunk_document, ChunkResult
from app.providers.chunkers.question_gen import generate_questions_for_chunks
from app.providers.chunkers.tokenizer_utils import token_count
from app.services.pipeline.query_preprocessing_service import QueryLLMService
from app.providers.embeddings.bge_m3 import BGEM3EmbeddingProvider
from app.providers.vectorstores.qdrant_store import QdrantStore
from app.providers.external.dotnet_document_client import DotNetDocumentClient
from app.providers.external.local_document_records import DotNetWithLocalFallback, LocalDocumentRecords
from app.config import settings

from app.core.exceptions import ProviderError

logger = logging.getLogger(__name__)
MAX_CHUNK_TOKENS = settings.MAX_CHUNK_TOKENS
class DocumentService:
    def __init__(
        self,
        documents: DocumentStore,
        retrieval: RetrievalService,
        query_llm_service: QueryLLMService | None = None,
        embedder: BGEM3EmbeddingProvider | None = None,
        vector_store: QdrantStore | None = None,
        dotnet_client: DotNetDocumentClient | None = None,
    ) -> None:
        self._documents = documents
        self._retrieval = retrieval
        self._query_llm_service = query_llm_service or QueryLLMService()
        self._embedder = embedder or BGEM3EmbeddingProvider()
        self._vector_store = vector_store or QdrantStore()
        self._local_only = dotnet_client is None and not settings.DOTNET_API_BASE_URL.strip()
        if dotnet_client is None and self._local_only:
            self._dotnet_client = LocalDocumentRecords(self._vector_store)
        elif dotnet_client is None or isinstance(dotnet_client, DotNetDocumentClient):
            # The real .NET server may be down: keep delete/restore working on the local store then.
            self._dotnet_client = DotNetWithLocalFallback(
                dotnet_client or DotNetDocumentClient(), LocalDocumentRecords(self._vector_store)
            )
        else:
            self._dotnet_client = dotnet_client

    async def ingest_pdf_sync(self, filename: str, content: bytes, progress_callback=None):
        if progress_callback:
            await progress_callback("extracting", 25, f"Extracting text, headings, and tables from '{filename}'...")
        try:
            full_text, headings, page_starts, tables = _extract_text_with_headings(content)
            clean_full_text, _ = mask_secrets(full_text)
            full_text = clean_full_text
            logger.info(f"Extracted {len(full_text)} characters, {len(headings)} headings, {len(tables)} tables, and {len(page_starts)} page starts from PDF '{filename}'")
        except Exception as exc:
            logger.error(f"Error parsing PDF '{filename}': {exc}")
            raise ValidationError(f"Could not parse PDF: {exc}") from exc

        if not full_text.strip():
            logger.warning(f"No extractable text found in PDF '{filename}'.")
            raise ValidationError("No extractable text found in PDF.")

        raw_chunks = _chunk_document(full_text, headings, tables)
        chunks = _annotate_chunks(full_text, page_starts, raw_chunks)
        if progress_callback:
            await progress_callback("chunking", 50, f"Decomposed into {len(chunks)} semantic chunks. Generating QA pairs...")

        doc = Document(name=filename, chunk_count=len(chunks), state="pending")
        logger.info(f"Document created: {doc.name} with {doc.chunk_count} chunks")

        dotnet_synced = False
        try:
            await self._dotnet_client.ingest_document_with_chunks(
                qdrant_doc_id=doc.id,
                doc_name=filename,
                chunks=[
                    {
                        "qdrantChunkId": c.id,
                        "chunkText": c.text,
                        "serialNumber": i + 1,
                        "pageStart": c.page_start,
                        "pageEnd": c.page_end,
                    }
                    for i, c in enumerate(chunks)
                ],
            )
            dotnet_synced = True
            logger.info(f"SQL metadata inserted (status=pending) for doc_id={doc.id}")
        except ProviderError as e:
            logger.warning("DotNet ingest skipped (unreachable) for doc_id=%s: %s", doc.id, e)

        if progress_callback:
            await progress_callback("embedding_indexing", 75, "Generating BGE-M3 vector embeddings and upserting into Qdrant collection...")
        # Step 2 (best-effort, 1 retry): questions + embeddings + Qdrant upsert
        qdrant_success = await self._embed_and_store_with_retry(doc.id, chunks)
        if progress_callback:
            await progress_callback("completed", 100, f"Document '{filename}' successfully indexed into knowledge matrix.")

        if qdrant_success:
            if dotnet_synced:
                try:
                    await self._dotnet_client.mark_document_completed(doc.id)
                    doc.state = "completed"
                    logger.info(f"Document {doc.id} marked completed in SQL")
                except ProviderError as e:
                    logger.error("mark_document_completed failed for doc_id=%s: %s", doc.id, e)
                    doc.state = "pending"
            else:
                doc.state = "completed"
        else:
            doc.state = "pending"
            logger.warning(
                "Qdrant embedding failed (after retry) for doc_id=%s — left 'pending', "
                "needs manual retry via /documents/%s/retry", doc.id, doc.id,
            )

        return doc, chunks

    async def _embed_and_store_with_retry(
        self,
        doc_id: str,
        chunks: list[ChunkResult],
        max_attempts: int = 2,
        delete_existing_questions: bool = False,
    ) -> bool:

        for attempt in range(1, max_attempts + 1):
            try:
                # 1. Generate questions for ALL chunks
                questions_per_chunk = await generate_questions_for_chunks(
                    self._query_llm_service,
                    [c.text for c in chunks],
                )

                # 2. Validate ALL chunks got questions
                if len(questions_per_chunk) != len(chunks):
                    raise LLMGenerationError(
                        f"Question generation incomplete for doc_id={doc_id}: "
                        f"expected {len(chunks)}, got {len(questions_per_chunk)}"
                    )

                for chunk, questions in zip(chunks, questions_per_chunk):
                    if not questions:
                        raise LLMGenerationError(
                            f"No questions generated for chunk_id={chunk.id}"
                        )

                    chunk.questions = questions

                # 3. Only after ALL questions succeed
                if delete_existing_questions:
                    for chunk in chunks:
                        await self._vector_store.delete_questions_by_chunk_id(
                            chunk.id
                        )

                # 4. Store only after everything above succeeds
                await self._embed_and_store(doc_id, chunks)

                logger.info(
                    "Successfully generated questions and stored all chunks "
                    "for doc_id=%s",
                    doc_id,
                )

                return True

            except LLMGenerationError as e:
                logger.warning(
                    "Question generation attempt %d/%d failed for doc_id=%s: %s",
                    attempt,
                    max_attempts,
                    doc_id,
                    e,
                )

                if attempt == max_attempts:
                    logger.error(
                        "Question generation failed after %d attempts "
                        "for doc_id=%s",
                        max_attempts,
                        doc_id,
                    )
                    raise

                # retry

            except Exception as e:
                logger.warning(
                    "Embed/store attempt %d/%d failed for doc_id=%s: %s",
                    attempt,
                    max_attempts,
                    doc_id,
                    e,
                )

                if attempt == max_attempts:
                    raise

                # retry

        return False

    async def _embed_and_store(self, doc_id: str, chunks: list[ChunkResult]) -> None:
        if not chunks:
            logger.warning(f"No chunks to embed and store for document ID '{doc_id}'.")
            return

        await self._vector_store.ensure_collection()
        chunk_texts = [c.text for c in chunks]
        chunk_embeddings = await asyncio.to_thread(self._embedder.embed, chunk_texts)
        logger.info(f"Embedded {len(chunk_texts)} chunks for document ID '{doc_id}'.")
        flat_questions: list[str] = []
        question_owner: list[int] = []
        for i, chunk in enumerate(chunks):
            for q in chunk.questions:
                flat_questions.append(q)
                question_owner.append(i)

        question_embeddings = (
            await asyncio.to_thread(self._embedder.embed, flat_questions)
            if flat_questions
            else {"dense": [], "sparse": []}
        )

        points = [
            self._vector_store.build_chunk_point(
                chunk_id=chunk.id,
                doc_id=doc_id,
                chunk_serial_no=chunk.serial_number,
                text=chunk.text,
                dense_vector=chunk_embeddings["dense"][i],
                sparse_weights=chunk_embeddings["sparse"][i],
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                word_count=chunk.word_count,
            )
            for i, chunk in enumerate(chunks)
        ]
        logger.info(f"Prepared {len(points)} chunk points for document ID '{doc_id}'.")
        for q_idx, owner_idx in enumerate(question_owner):
            chunk = chunks[owner_idx]
            points.append(
                self._vector_store.build_question_point(
                    doc_id=doc_id,
                    parent_chunk_id=chunk.id,
                    parent_chunk_serial_no=chunk.serial_number, 
                    question=flat_questions[q_idx],
                    dense_vector=question_embeddings["dense"][q_idx],
                    sparse_weights=question_embeddings["sparse"][q_idx],
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                )
            )
        logger.info(f"Prepared {len(flat_questions)} question points for document ID '{doc_id}'.")
        await self._vector_store.upsert_points(points)

    async def delete_document(self, doc_id: str) -> dict:
        """
        Soft-deletes a document. SQL is the source of truth and must succeed
        first — once it does, the document is correctly considered deleted
        regardless of what happens next. Qdrant is then soft-deleted
        (is_deleted=true on every chunk/question point), and once that
        succeeds SQL is confirmed via mark_doc_deleted_status. If either of
        those two steps fails, the document is still correctly hidden (the
        SQL soft-delete flag plus the search-side is_deleted filter already
        exclude it), and POST /documents/{doc_id}/retry-delete can be called
        later to finish whichever step didn't complete.
        """
        logger.info(f"Soft-deleting document doc_id={doc_id}")
        await self._dotnet_client.delete_document(doc_id)
        logger.info(f"SQL soft-delete confirmed for doc_id={doc_id}")
        return await self._finish_qdrant_soft_delete(doc_id)

    async def retry_delete(self, doc_id: str) -> dict:
        """
        Manually re-attempts whichever leg of a soft delete didn't complete
        for a document already marked deleted in SQL — the Qdrant payload
        flip and/or the mark_doc_deleted_status confirmation. Both steps are
        idempotent, so this is safe to call even if one or both already
        succeeded.
        """
        logger.info(f"Retrying soft-delete sync for doc_id={doc_id}")
        return await self._finish_qdrant_soft_delete(doc_id)

    async def _finish_qdrant_soft_delete(self, doc_id: str) -> dict:
        try:
            await self._vector_store.soft_delete_by_doc_id(doc_id)
        except Exception as e:
            logger.error(
                f"Qdrant soft-delete failed for doc_id={doc_id}: {e}. Document remains "
                f"soft-deleted in SQL — call retry-delete to finish."
            )
            if self._local_only:
                raise ProviderError("The document could not be deleted from the local store. Please try again.") from e
            return {"status": "deleted", "doc_id": doc_id, "vector_store_synced": False, "deletion_confirmed": False}

        logger.info(f"Qdrant soft-delete complete for doc_id={doc_id}")

        try:
            await self._dotnet_client.mark_doc_deleted_status(doc_id)
        except ProviderError as e:
            logger.error(
                f"mark_doc_deleted_status failed for doc_id={doc_id}: {e}. Qdrant is soft-deleted "
                f"but SQL deletion wasn't confirmed — call retry-delete to finish."
            )
            return {"status": "deleted", "doc_id": doc_id, "vector_store_synced": True, "deletion_confirmed": False}

        logger.info(f"Deletion confirmed in SQL for doc_id={doc_id}")
        return {"status": "deleted", "doc_id": doc_id, "vector_store_synced": True, "deletion_confirmed": True}

    async def permanently_delete_document(self, doc_id: str) -> dict:
        """
        Permanently (irreversibly) deletes a document — the opposite order
        from soft-delete: Qdrant goes FIRST here, and .NET is only called
        once Qdrant's points are confirmed physically gone. Unlike
        soft-delete/restore, there's no retry path afterward, so any
        failure at any step halts the whole operation instead of leaving a
        partially-completed state to fix up later.
        """
        logger.info(f"Permanently deleting document doc_id={doc_id}")

        if not await self._vector_store.is_healthy():
            logger.error(f"Qdrant is unreachable — aborting permanent delete for doc_id={doc_id}")
            raise ProviderError("Qdrant is not reachable. Permanent delete aborted — nothing was changed.")

        try:
            await self._vector_store.hard_delete_by_doc_id(doc_id)
        except Exception as e:
            logger.error(f"Qdrant hard-delete failed for doc_id={doc_id}: {e}")
            raise ProviderError(f"Failed to permanently delete document from Qdrant: {e}") from e

        logger.info(f"Qdrant points permanently deleted for doc_id={doc_id}")

        await self._dotnet_client.permanently_delete_document(doc_id)
        logger.info(f"Permanent delete confirmed in SQL for doc_id={doc_id}")

        return {"status": "permanently_deleted", "doc_id": doc_id}

    async def restore_document(self, doc_id: str) -> dict:
        """
        Restores a soft-deleted document. SQL is the source of truth and
        must succeed first — once it does, the document is correctly
        considered restored regardless of what happens next. Qdrant is then
        restored (is_deleted=false on every chunk/question point). If that
        step fails, the document is still correctly visible via SQL, but
        search results won't include it until POST
        /documents/{doc_id}/retry-restore is called to finish the Qdrant leg.
        """
        logger.info(f"Restoring document doc_id={doc_id}")
        await self._dotnet_client.restore_document(doc_id)
        logger.info(f"SQL restore confirmed for doc_id={doc_id}")
        return await self._finish_qdrant_restore(doc_id)

    async def retry_restore(self, doc_id: str) -> dict:
        """
        Manually re-attempts the Qdrant leg of a restore for a document
        already restored in SQL. Idempotent, safe to call repeatedly.
        """
        logger.info(f"Retrying restore sync for doc_id={doc_id}")
        return await self._finish_qdrant_restore(doc_id)

    async def _finish_qdrant_restore(self, doc_id: str) -> dict:
        try:
            await self._vector_store.restore_by_doc_id(doc_id)
        except Exception as e:
            logger.error(
                f"Qdrant restore failed for doc_id={doc_id}: {e}. Document remains "
                f"restored in SQL — call retry-restore to finish."
            )
            if self._local_only:
                raise ProviderError("The document could not be restored in the local store. Please try again.") from e
            return {"status": "restored", "doc_id": doc_id, "vector_store_synced": False}

        logger.info(f"Qdrant restore complete for doc_id={doc_id}")
        return {"status": "restored", "doc_id": doc_id, "vector_store_synced": True}

    async def retry_document_embedding(self, doc_id: str) -> dict:
        sql_chunks = await self._dotnet_client.get_chunks_by_document(doc_id)
        if not sql_chunks:
            logger.warning(f"No chunks found in SQL for doc_id={doc_id!r} — cannot retry")
            raise ValidationError(f"No chunks found in SQL for doc_id={doc_id!r}")

        logger.info(f"Fetched {len(sql_chunks)} chunks from SQL for doc_id={doc_id}")

        chunks = [
            ChunkResult(
                id=c["qdrantChunkId"],
                text=c["chunkText"],
                word_count=len(c["chunkText"].split()),
                page_start=c["pageStart"],   
                page_end=c["pageEnd"],
                serial_number=c["serialNumber"],      
            )
            for c in sorted(sql_chunks, key=lambda x: x["serialNumber"])
        ]

        success = await self._embed_and_store_with_retry(doc_id, chunks, max_attempts=2, delete_existing_questions=True,)

        if not success:
            logger.warning(f"Retry embedding failed again for doc_id={doc_id} — left 'pending'")
            return {"status": "pending", "doc_id": doc_id, "message": "Retry failed again — try later."}

        await self._dotnet_client.mark_document_completed(doc_id)
        logger.info(f"Retry embedding succeeded for doc_id={doc_id} — marked completed in SQL")
        return {"status": "completed", "doc_id": doc_id}

    async def get_all_chunks_ordered(self, collection_name: str | None = None) -> list[dict]:
        """
        Returns every chunk in the collection (across all documents),
        ordered so that each chunk is immediately followed by its related
        questions: [chunk_1, q1_1, q1_2, chunk_2, q2_1, ...].
        No embeddings included. Chunks are ordered by (doc_id, chunk_serial_no).
        """
        logger.info(f"Fetching all chunks/questions ordered (collection={collection_name or 'default'})")
        points = await self._vector_store.get_all_points(collection_name)
        logger.info(f"Retrieved {len(points)} raw points from vector store")

        chunks_by_id: dict[str, dict] = {}
        questions_by_chunk_id: dict[str, list[dict]] = {}

        for point in points:
            payload = point.payload or {}
            ptype = payload.get("type")

            if ptype == "chunk":
                chunks_by_id[payload["chunk_id"]] = {
                    "type": "chunk",
                    "doc_id": payload.get("doc_id"),
                    "chunk_id": payload["chunk_id"],
                    "chunk_serial_no": payload.get("chunk_serial_no"),
                    "text": payload.get("text"),
                    "char_count": len(payload.get("text", "")),
                    "word_count": payload.get("word_count"),
                    "page_start": payload.get("page_start"),
                    "page_end": payload.get("page_end"),
                    "is_deleted": payload.get("is_deleted", False),
                }
            elif ptype == "question":
                parent_id = payload.get("parent_chunk_id")
                questions_by_chunk_id.setdefault(parent_id, []).append({
                    "type": "question",
                    "doc_id": payload.get("doc_id"),
                    "parent_chunk_id": parent_id,
                    "parent_chunk_serial_no": payload.get("parent_chunk_serial_no"),
                    "question": payload.get("question"),
                    "page_start": payload.get("page_start"),
                    "page_end": payload.get("page_end"),
                    "is_deleted": payload.get("is_deleted", False),
                })
            else:
                logger.warning(f"Encountered point with unknown/missing type: {ptype!r} (point payload keys: {list(payload.keys())})")

        sorted_chunks = sorted(
            chunks_by_id.values(),
            key=lambda c: (c.get("doc_id") or "", c.get("chunk_serial_no") or 0),
        )

        ordered: list[dict] = []
        for chunk in sorted_chunks:
            ordered.append(chunk)
            ordered.extend(questions_by_chunk_id.get(chunk["chunk_id"], []))

        logger.info(
            f"Assembled {len(sorted_chunks)} chunks and {len(ordered) - len(sorted_chunks)} questions "
            f"into {len(ordered)} ordered items"
        )

        return ordered


    async def edit_chunk(self, chunk_id: str, new_text: str) -> dict:
        """
        User-triggered chunk edit:
        1. मौजूदा chunk की सारी details SQL से लाओ (doc_id, page numbers, आदि)
        2. नया text validate करो (token-limited, ~500-550 words, hard reject)
        3. SQL में text update करो (status='pending')
        4. उन्हीं पुराने values (page_start/page_end/doc_id) + नया text लेकर
           fresh questions generate करो, embed करो, Qdrant में upsert करो
           (1 retry on failure)
        5. success पर सिर्फ़ इसी chunk को 'completed' mark करो
        """
        # Step 1: पहले पूरी existing details लाओ
        existing = await self._dotnet_client.get_single_chunk(chunk_id)

        # Step 2: नया text validate करो
        new_text = mask_secrets(new_text.strip())[0]
        if not new_text:
            raise ValidationError("Chunk text cannot be empty.")

        edit_token_count = token_count(new_text)
        if edit_token_count > MAX_CHUNK_TOKENS:
            raise ValidationError(
                f"Chunk exceeds max length for edit mode: {edit_token_count} tokens "
                f"(limit is {MAX_CHUNK_TOKENS} tokens, roughly 500-550 words). Please shorten the text.",
                details={
                    "reason": "CHUNK_TOKEN_LIMIT_EXCEEDED",
                    "max_tokens": MAX_CHUNK_TOKENS,
                    "chunks": [{"chunk_id": chunk_id, "token_count": edit_token_count}],
                },
            )

        word_count = len(new_text.split())

        doc_id = existing["qdrantDocId"]

        # Step 3 (hard dependency): SQL पहले update
        await self._dotnet_client.update_chunk_text(chunk_id, new_text)

        # Step 4 (best-effort, 1 retry): पुराने page numbers + नया text
        edited_chunk = ChunkResult(
            id=chunk_id,
            text=new_text,
            word_count=word_count,
            page_start=existing["pageStart"],
            page_end=existing["pageEnd"],
            serial_number=existing["serialNumber"],
        )

        success = await self._embed_and_store_with_retry(doc_id=doc_id, chunks=[edited_chunk], delete_existing_questions=True,)

        if success:
            await self._dotnet_client.mark_chunk_completed(chunk_id)
            return {"status": "completed", "doc_id": doc_id, "chunk_id": chunk_id, "word_count": word_count}

        logger.warning(
            "Qdrant re-embed failed (after retry) for chunk_id=%s (doc_id=%s) — left 'pending'.",
            chunk_id, doc_id,
        )
        return {
            "status": "pending",
            "doc_id": doc_id,
            "chunk_id": chunk_id,
            "message": "Sync failed — try editing again to retry.",
        }


    async def bulk_edit_chunks(self, doc_id: str, edits: list[dict]) -> list[dict]:
        """
        doc_id: qdrantDocId all chunks belong to
        edits: [{"chunk_id": str, "new_text": str}, ...]

        All-or-nothing validation upfront (existence + doc ownership +
        token limit) — if ANY chunk fails validation, the whole request
        is rejected, nothing touches SQL. Once validation passes, SQL is
        bulk-updated in one call. From there, each chunk is embedded+synced
        to Qdrant INDEPENDENTLY (Option B) — one chunk's Qdrant failure
        doesn't affect the others; each gets its own 'completed'/'pending'
        outcome.
        """
        if not edits:
            raise ValidationError("No chunks provided to edit.")

        chunk_ids = [e["chunk_id"] for e in edits]
        new_text_by_id = {e["chunk_id"]: mask_secrets(e["new_text"].strip())[0] for e in edits}

        # Step 1: existing details लाओ, existence validate करो
        existing_chunks = await self._dotnet_client.get_chunks_by_ids(chunk_ids)
        existing_by_id = {c["qdrantChunkId"]: c for c in existing_chunks}

        missing = [cid for cid in chunk_ids if cid not in existing_by_id]
        if missing:
            raise ValidationError(f"Chunk(s) not found: {missing}. No changes were made.")

        mismatched = [cid for cid in chunk_ids if existing_by_id[cid]["qdrantDocId"] != doc_id]
        if mismatched:
            raise ValidationError(
                f"Chunk(s) do not belong to doc_id {doc_id!r}: {mismatched}. No changes were made."
            )

        # Step 2: token-count validate करो — सबका, upfront, all-or-nothing
        too_long = []
        for cid, text in new_text_by_id.items():
            if not text:
                raise ValidationError(f"Chunk {cid!r} text cannot be empty. No changes were made.")
            tok = token_count(text)
            if tok > MAX_CHUNK_TOKENS:
                too_long.append((cid, tok))

        if too_long:
            details_text = ", ".join(
                f"Chunk ID {cid} has {tok} tokens (maximum allowed: {MAX_CHUNK_TOKENS} tokens)"
                for cid, tok in too_long
            )

            raise ValidationError(
                f"Chunk size limit exceeded. "
                f"Each chunk can contain a maximum of {MAX_CHUNK_TOKENS} tokens. ",
                details={
                    "reason": "CHUNK_TOKEN_LIMIT_EXCEEDED",
                    "max_tokens": MAX_CHUNK_TOKENS,
                    "chunks": [
                        {"chunk_id": cid, "token_count": tok}
                        for cid, tok in too_long
                    ],
                },
            )

        # Step 3 (hard dependency): SQL में सारे chunks एक साथ update, status='pending'
        await self._dotnet_client.update_bulk_chunk_text(
            doc_id,
            [{"qdrantChunkId": cid, "chunkText": new_text_by_id[cid]} for cid in chunk_ids]
        )
        logger.info("Bulk SQL update done for %d chunks (status=pending)", len(chunk_ids))

        # Step 4 (best-effort, per-chunk independent, 1 retry each)
        results: list[dict] = []
        for cid in chunk_ids:
            existing = existing_by_id[cid]
            new_text = new_text_by_id[cid]

            edited_chunk = ChunkResult(
                id=cid,
                text=new_text,
                word_count=len(new_text.split()),
                page_start=existing["pageStart"],
                page_end=existing["pageEnd"],
                serial_number=existing["serialNumber"],
            )

            success = await self._embed_and_store_with_retry(
                doc_id=doc_id,
                chunks=[edited_chunk],
                delete_existing_questions=True,
            )

            if success:
                await self._dotnet_client.mark_chunk_completed(cid)
                results.append({"chunk_id": cid, "doc_id": doc_id, "status": "completed"})
            else:
                logger.warning("Bulk-edit: Qdrant sync failed for chunk_id=%s (doc_id=%s) — left 'pending'.", cid, doc_id)
                results.append({
                    "chunk_id": cid, "doc_id": doc_id, "status": "pending",
                    "message": "Sync failed — retry via /documents/{doc_id}/retry-pending",
                })

        # Step 5 (best-effort): if every chunk in this batch synced successfully,
        # tell SQL the document's edit is fully completed.
        still_pending = [r["chunk_id"] for r in results if r["status"] == "pending"]
        if not still_pending:
            try:
                await self._dotnet_client.mark_document_edit_completed(doc_id)
                logger.info("Bulk-edit: doc_id=%s marked edit-completed (all %d chunks synced)", doc_id, len(chunk_ids))
            except ProviderError as e:
                logger.error("mark_document_edit_completed failed for doc_id=%s: %s", doc_id, e)

        return results

    async def retry_pending_chunks(self, doc_id: str) -> dict:
        """
        Retries ONLY the chunks currently 'pending' under a document —
        unlike retry_document_embedding (which re-embeds every chunk),
        this leaves already-'completed' chunks untouched.
        """
        pending_chunks = await self._dotnet_client.get_pending_chunks_by_document(doc_id)

        if not pending_chunks:
            return {"doc_id": doc_id, "retried": 0, "completed": 0, "still_pending": 0, "message": "No pending chunks."}

        completed_count = 0
        still_pending: list[str] = []

        for c in pending_chunks:
            chunk = ChunkResult(
                id=c["qdrantChunkId"],
                text=c["chunkText"],
                word_count=len(c["chunkText"].split()),
                page_start=c["pageStart"],
                page_end=c["pageEnd"],
                serial_number=c["serialNumber"],
            )

            success = await self._embed_and_store_with_retry(
                doc_id=doc_id,
                chunks=[chunk],
                delete_existing_questions=True,
            )

            if success:
                await self._dotnet_client.mark_chunk_completed(chunk.id)
                completed_count += 1
            else:
                still_pending.append(chunk.id)

        message = None
        if not still_pending:
            try:
                await self._dotnet_client.mark_document_edit_completed(doc_id)
                message = "All pending chunks synced — document marked completed."
            except ProviderError as e:
                logger.error("mark_document_edit_completed failed for doc_id=%s: %s", doc_id, e)
                message = "All pending chunks synced, but failed to mark document completed."

        return {
            "doc_id": doc_id,
            "retried": len(pending_chunks),
            "completed": completed_count,
            "still_pending": len(still_pending),
            "still_pending_chunk_ids": still_pending,
            "message": message,
        }

    
    async def reset_vector_collection(self) -> None:
        """Admin-only: wipes the entire Qdrant collection."""
        logger.warning("Admin action: wiping entire Qdrant vector collection")
        try:
            await self._vector_store.delete_collection()
        except Exception as e:
            logger.error(f"Failed to wipe vector collection: {e}")
            raise ProviderError("Failed to wipe vector collection") from e
        logger.info("Vector collection wiped successfully")