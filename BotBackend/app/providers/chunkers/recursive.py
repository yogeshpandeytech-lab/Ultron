from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO
import fitz  # pymupdf
import bisect
import uuid
from app.config import settings
from app.providers.chunkers.tokenizer_utils import token_count
# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

MIN_CHUNK_TOKENS = settings.MIN_CHUNK_TOKENS
MAX_CHUNK_TOKENS = settings.MAX_CHUNK_TOKENS
SENTENCE_SEARCH_WINDOW_TOKENS = settings.SENTENCE_SEARCH_WINDOW_TOKENS
MAX_TABLE_CHUNK_TOKENS = settings.MAX_TABLE_CHUNK_TOKENS
OVERLAP_WORDS = settings.OVERLAP_WORDS
SENTENCE_BREAK_OVERLAP_WORDS = settings.SENTENCE_BREAK_OVERLAP_WORDS

_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "e.g", "i.e", "no", "fig", "figs", "vol", "pp", "op", "cf", "al",
    "govt", "dept", "univ", "co", "inc", "ltd", "ave", "blvd",
}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------
    # offset into the full extracted text
@dataclass
class _Heading:
    text: str
    level: int
    start_char: int
    end_char: int


@dataclass
class _Table:
    """A table detected on a page, already serialized to markdown. `page` is
    1-indexed; a table is always confined to a single PDF page (find_tables()
    runs per-page), so start_char..end_char never crosses a page boundary."""
    markdown: str
    header: list[str]
    rows: list[list[str]]
    page: int
    start_char: int
    end_char: int


@dataclass
class _TextBlock:
    heading: str | None
    text: str
    level: int | None = None   # None for headingless / continuation text


@dataclass
class _TableBlock:
    markdown: str
    header: list[str]
    rows: list[list[str]]
    page: int
    end_char: int


@dataclass
class _KnownSpanChunk:
    """A finished chunk whose page range is already known exactly (tables),
    so _annotate_chunks doesn't need to anchor-search full_text for it."""
    text: str
    page_start: int
    page_end: int
    end_char: int


@dataclass
class ChunkResult:
    id: str
    text: str
    word_count: int
    page_start: int
    page_end: int
    serial_number: int = 0
    questions: list[str] = field(default_factory=list)


def _group_into_runs(items: list[dict]) -> list[list[dict]]:
    """Group consecutive line items (same page, same size/bold) so a wrapped
    heading-styled paragraph is classified as one unit, not line-by-line.
    A table item never groups with anything — it always stands alone."""
    runs: list[list[dict]] = []
    current: list[dict] = []
    for item in items:
        if item["kind"] == "table":
            if current:
                runs.append(current)
                current = []
            runs.append([item])
            continue
        if current and (
            current[-1]["kind"] == "table"
            or item["page"] != current[-1]["page"]
            or abs(item["size"] - current[-1]["size"]) > 0.5
            or item["bold"] != current[-1]["bold"]
        ):
            runs.append(current)
            current = []
        current.append(item)
    if current:
        runs.append(current)
    return runs


def _page_for_offset(page_starts: list[int], offset: int) -> int:
    """1-indexed page number containing `offset`."""
    if not page_starts:
        return 1
    idx = bisect.bisect_right(page_starts, offset) - 1
    return max(idx, 0) + 1


def _locate_chunk_span(full_text: str, chunk_text: str, search_from: int) -> tuple[int, int]:
    """
    Best-effort location of a chunk's original span in full_text, searching
    forward from search_from so chunks stay in document order. Anchors on the
    chunk's first line since splitting re-joins text with whitespace/newlines
    normalized, so an exact match on the whole chunk isn't reliable.
    """
    anchor = chunk_text.strip().split("\n", 1)[0][:80]
    idx = full_text.find(anchor, search_from)
    if idx == -1:
        idx = full_text.find(anchor)
    if idx == -1:
        idx = search_from
    end = idx + len(chunk_text)
    return idx, min(end, len(full_text))


def _annotate_chunks(full_text: str, page_starts: list[int], chunks: list) -> list[ChunkResult]:
    results: list[ChunkResult] = []
    cursor = 0
    for i, chunk in enumerate(chunks):
        if isinstance(chunk, _KnownSpanChunk):
            results.append(
                ChunkResult(
                    id=str(uuid.uuid4()),
                    text=chunk.text,
                    word_count=_word_count(chunk.text),
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    serial_number=i + 1,
                )
            )
            cursor = max(cursor, chunk.end_char)
            continue

        start, end = _locate_chunk_span(full_text, chunk, cursor)
        cursor = max(start, cursor)
        results.append(
            ChunkResult(
                id=str(uuid.uuid4()),
                text=chunk,
                word_count=_word_count(chunk),
                page_start=_page_for_offset(page_starts, start),
                page_end=_page_for_offset(page_starts, max(end - 1, start)),
                serial_number=i + 1,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Table detection + markdown serialization (pymupdf find_tables)
# ---------------------------------------------------------------------------


def _clean_cell(cell) -> str:
    text = (cell or "").strip().replace("\n", " ")
    return text.replace("|", "\\|")


def _normalize_row(row: list, width: int) -> list[str]:
    cells = [_clean_cell(c) for c in row[:width]]
    while len(cells) < width:
        cells.append("")
    return cells


def _table_to_markdown(header: list[str], rows: list[list[str]]) -> str:
    def fmt_row(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    lines = [fmt_row(header), fmt_row(["---"] * len(header))]
    lines.extend(fmt_row(r) for r in rows)
    return "\n".join(lines)


def _point_in_bbox(x: float, y: float, bbox) -> bool:
    x0, y0, x1, y1 = bbox
    return x0 <= x <= x1 and y0 <= y <= y1


def _extract_tables_for_page(page) -> list[dict]:
    """
    Detects tables on a page via pymupdf's find_tables() and serializes each
    to markdown. Tables with fewer than 2 rows or 2 columns are skipped —
    those are usually a misdetected bordered paragraph, not real tabular
    data.
    """
    results: list[dict] = []
    try:
        finder = page.find_tables()
    except Exception:
        return results

    for table in finder.tables:
        try:
            raw_rows = table.extract()
        except Exception:
            continue
        if not raw_rows or len(raw_rows) < 2 or len(raw_rows[0]) < 2:
            continue

        width = len(raw_rows[0])
        header = _normalize_row(raw_rows[0], width)
        rows = [_normalize_row(r, width) for r in raw_rows[1:]]
        results.append({
            "bbox": table.bbox,
            "header": header,
            "rows": rows,
            "markdown": _table_to_markdown(header, rows),
        })
    return results


# ---------------------------------------------------------------------------
# Heading detection via font size (pymupdf)
# ---------------------------------------------------------------------------


def _extract_text_with_headings(pdf_bytes: bytes) -> tuple[str, list[_Heading], list[int], list[_Table]]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    line_records: list[dict] = []
    for page in doc:
        page_tables = _extract_tables_for_page(page)
        page_dict = page.get_text("dict")
        page_items: list[dict] = []

        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            bbox = block.get("bbox", (0, 0, 0, 0))
            cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
            if any(_point_in_bbox(cx, cy, t["bbox"]) for t in page_tables):
                # This block's text belongs to a detected table — represented
                # by the table's own markdown instead of loose lines.
                continue
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                if not spans:
                    continue
                text = "".join(s["text"] for s in spans).strip()
                if not text:
                    continue
                size = max(s["size"] for s in spans)
                is_bold = any(_is_bold(s) for s in spans)
                y0 = line.get("bbox", (0, 0, 0, 0))[1]
                page_items.append({
                    "kind": "line", "text": text, "size": size, "bold": is_bold,
                    "page": page.number, "y0": y0,
                })

        for t in page_tables:
            page_items.append({
                "kind": "table", "page": page.number, "y0": t["bbox"][1],
                "markdown": t["markdown"], "header": t["header"], "rows": t["rows"],
            })

        # Interleave tables into reading order alongside the surrounding
        # lines (top-to-bottom on the page).
        page_items.sort(key=lambda it: it["y0"])
        line_records.extend(page_items)

    doc.close()

    if not line_records:
        return "", [], [], []

    line_only = [r for r in line_records if r["kind"] == "line"]
    if not line_only:
        # A doc that's all tables, no body text at all.
        body_size = 1.0
    else:
        sizes = sorted(r["size"] for r in line_only)
        body_size = sizes[len(sizes) // 2]

    def classify(rec: dict) -> int | None:
        size, bold, text = rec["size"], rec["bold"], rec["text"]
        word_count = len(text.split())
        if word_count > 15:
            return None
        if size >= body_size * 1.4:
            return 1
        if size >= body_size * 1.15 or (bold and size >= body_size * 1.05):
            return 2
        return None

    full_text_parts: list[str] = []
    headings: list[_Heading] = []
    tables: list[_Table] = []
    page_starts: list[int] = []
    cursor = 0
    current_page = -1

    for run in _group_into_runs(line_records):
        if run[0]["kind"] == "table":
            item = run[0]
            if item["page"] != current_page:
                current_page = item["page"]
                page_starts.append(cursor)
            start_char = cursor
            block_text = item["markdown"] + "\n\n"
            full_text_parts.append(block_text)
            cursor += len(block_text)
            tables.append(_Table(
                markdown=item["markdown"], header=item["header"], rows=item["rows"],
                page=item["page"] + 1, start_char=start_char, end_char=cursor,
            ))
            continue

        run_text = " ".join(r["text"] for r in run)
        run_level = classify({"size": run[0]["size"], "bold": run[0]["bold"], "text": run_text})
        run_start_char = cursor

        for rec in run:
            if rec["page"] != current_page:
                current_page = rec["page"]
                page_starts.append(cursor)
            chunk = rec["text"] + "\n"
            full_text_parts.append(chunk)
            cursor += len(chunk)

        if run_level is not None:
            headings.append(_Heading(text=run_text, level=run_level, start_char=run_start_char, end_char=cursor))

    return "".join(full_text_parts), headings, page_starts, tables


def _is_bold(span: dict) -> bool:
    flags = span.get("flags", 0)
    font_name = span.get("font", "").lower()
    # pymupdf bold bit is 2**4 (16) in span flags; also check font name as backup
    return bool(flags & 16) or "bold" in font_name


# ---------------------------------------------------------------------------
# Sentence-aware splitting (handles "F.S. Raman", "Mr. J. D. Bakshi", etc.)
# ---------------------------------------------------------------------------
_SENTENCE_END_RE = re.compile(r"([.!?])(\s+)(?=[A-Z0-9\"'\(])")


def _is_abbreviation_boundary(text: str, period_index: int) -> bool:
    """
    Return True if the period at period_index is NOT a real sentence end
    (i.e. it's part of an abbreviation or an initial like 'J.' in 'J. D. Bakshi').
    """
    # Look at the word immediately before the period.
    before = text[:period_index]
    match = re.search(r"([A-Za-z]+)$", before)
    if match:
        word = match.group(1)
        # Single letter immediately before the period => an initial, e.g. "J."
        if len(word) == 1:
            return True
        if word.lower() in _ABBREVIATIONS:
            return True

    # Also check for a dotted-initials run just before, e.g. "F.S." before "Raman"
    # Pattern: one-or-more "X." groups ending right at period_index.
    tail = text[max(0, period_index - 6):period_index + 1]
    if re.fullmatch(r"(?:[A-Z]\.){1,3}", tail):
        return True

    return False


def _split_into_sentences(text: str) -> list[str]:
    """
    Split text into sentences, being careful not to split on periods that
    belong to abbreviations or initials (F.S. Raman, Mr. J. D. Bakshi, etc.).
    """
    sentences: list[str] = []
    start = 0
    for m in _SENTENCE_END_RE.finditer(text):
        period_index = m.start(1)
        if _is_abbreviation_boundary(text, period_index):
            continue
        end = m.end(1)
        sentences.append(text[start:end].strip())
        start = m.end(0)
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return [s for s in sentences if s]


def _find_sentence_break_in_window(text: str, max_tokens: int, window_tokens: int) -> int | None:
    """
    Search `text` for a sentence boundary whose cumulative token count falls
    within [max_tokens - window_tokens, max_tokens] — i.e. never past the cap.
    Returns the char offset of the boundary closest to max_tokens (without
    exceeding it), or None if no boundary falls in that window.
    """
    sentences = _split_into_sentences(text)
    if not sentences:
        return None

    min_tokens = max(max_tokens - window_tokens, 0)
    offset = 0
    best_offset = None
    best_tokens = -1

    for sent in sentences:
        offset += len(sent)
        while offset < len(text) and text[offset] in " \n\t":
            offset += 1
        tok = token_count(text[:offset])

        if tok > max_tokens:
            break
        if tok >= min_tokens and tok > best_tokens:
            best_tokens = tok
            best_offset = offset

    return best_offset
# ---------------------------------------------------------------------------
# Section building from headings + tables
# ---------------------------------------------------------------------------
def _build_blocks(full_text: str, headings: list[_Heading], tables: list[_Table]) -> list:
    """
    Walks full_text once, cutting it at heading and table boundaries into an
    ordered list of _TextBlock / _TableBlock. A section's heading is tagged
    only onto the first text block after it — if a table interrupts a
    section, the text resuming after the table is a plain continuation, not
    a fresh heading-tagged block.
    """
    markers: list[tuple[int, int, str, object]] = (
        [(h.start_char, h.end_char, "heading", h) for h in headings]
        + [(t.start_char, t.end_char, "table", t) for t in tables]
    )
    markers.sort(key=lambda m: m[0])

    blocks: list = []
    cursor = 0
    current_heading: str | None = None
    current_level: int | None = None
    heading_pending = False

    def flush_text(end: int) -> None:
        nonlocal cursor, heading_pending
        body = full_text[cursor:end].strip()
        if body:
            if heading_pending:
                blocks.append(_TextBlock(heading=current_heading, text=body, level=current_level))
                heading_pending = False
            else:
                blocks.append(_TextBlock(heading=None, text=body, level=None))
        cursor = end

    for start, end, kind, obj in markers:
        if start < cursor:
            continue  # defensive: overlapping/out-of-order marker
        if kind == "heading":
            flush_text(start)
            current_heading = obj.text
            current_level = obj.level
            heading_pending = True
            cursor = end
        else:
            flush_text(start)
            blocks.append(_TableBlock(
                markdown=obj.markdown, header=obj.header, rows=obj.rows,
                page=obj.page, end_char=obj.end_char,
            ))
            cursor = end

    flush_text(len(full_text))
    return blocks


# ---------------------------------------------------------------------------
# Chunking: heading-first, falling back to paragraph, falling back to
# sentence-boundary splitting, all bounded to MIN/MAX_CHUNK_TOKENS. Tables
# are always isolated into their own chunk(s), row-split if oversized.
# ---------------------------------------------------------------------------
def _word_count(text: str) -> int:
    return len(text.split())


def _split_by_paragraph(text: str) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return paras if paras else ([text.strip()] if text.strip() else [])


def _prepend_overlap(piece: str, tail: str, overlap_words: int) -> str:
    """Carries the last `overlap_words` words of `piece` onto the front of
    `tail` so context isn't lost at a sentence-boundary split seam."""
    if not tail or overlap_words <= 0:
        return tail
    piece_words = piece.split()
    overlap = piece_words[-overlap_words:]
    return (" ".join(overlap) + " " + tail) if overlap else tail


def _hard_cut_to_token_budget(remaining: str) -> tuple[str, str]:
    """
    No sentence boundary found in the search window. Binary-searches the
    largest word-aligned prefix of `remaining` that still fits within
    MAX_CHUNK_TOKENS, then carries the last OVERLAP_WORDS words forward into
    the next piece so context isn't lost at the seam.
    """
    words = remaining.split()
    lo, hi, best = 1, len(words), 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if token_count(" ".join(words[:mid])) <= MAX_CHUNK_TOKENS:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1

    piece = " ".join(words[:best])
    rest_words = words[best:]
    if rest_words:
        overlap = words[max(0, best - OVERLAP_WORDS):best]
        new_remaining = " ".join(overlap + rest_words)
    else:
        new_remaining = ""
    return piece, new_remaining


def _split_long_text(text: str) -> list[str]:
    """
    Split a block of text (no usable heading structure) into chunks between
    MIN_CHUNK_TOKENS and MAX_CHUNK_TOKENS. Paragraphs are accumulated into a
    buffer; the buffer is only committed once it reaches MIN_CHUNK_TOKENS —
    it is never flushed early just because the next paragraph would push it
    over MAX_CHUNK_TOKENS. If accumulating pushes the buffer past MAX, the
    buffer is cut at the nearest sentence boundary (or hard-cut with
    overlap), the finished piece(s) are emitted, and the tail piece is kept
    as the new buffer so it can keep absorbing more text instead of
    shipping under MIN_CHUNK_TOKENS.
    """
    chunks: list[str] = []
    buffer_words: list[str] = []

    def buffer_text() -> str:
        return " ".join(buffer_words)

    def commit_if_oversized():
        if token_count(buffer_text()) > MAX_CHUNK_TOKENS:
            combined = buffer_text()
            buffer_words.clear()
            pieces = _split_paragraph_by_sentence(combined)
            if pieces:
                chunks.extend(pieces[:-1])
                buffer_words.extend(pieces[-1].split())

    for para in _split_by_paragraph(text):
        if token_count(para) > MAX_CHUNK_TOKENS:
            # Fold any pending buffer into the front of this paragraph
            # (even if under MIN) instead of flushing it standalone.
            combined = (buffer_text() + " " + para).strip() if buffer_words else para
            buffer_words.clear()
            pieces = _split_paragraph_by_sentence(combined)
            if pieces:
                chunks.extend(pieces[:-1])
                buffer_words.extend(pieces[-1].split())
            continue

        buffer_words.extend(para.split())
        commit_if_oversized()

    if buffer_words:
        chunks.append(buffer_text())

    # trailing undersized safety net (kept from before)
    if len(chunks) >= 2 and token_count(chunks[-1]) < MIN_CHUNK_TOKENS:
        combined_text = chunks[-2] + " " + chunks[-1]
        if token_count(combined_text) <= MAX_CHUNK_TOKENS:
            last = chunks.pop()
            chunks[-1] = chunks[-1] + " " + last

    return chunks


def _split_paragraph_by_sentence(para: str) -> list[str]:
    """
    Split an over-long paragraph into pieces capped at MAX_CHUNK_TOKENS.
    Tries a sentence boundary within the last SENTENCE_SEARCH_WINDOW_TOKENS
    tokens before the cap first — when found, carries SENTENCE_BREAK_OVERLAP_WORDS
    words forward so adjacent chunks retain context across the seam. If no
    boundary exists, hard-cuts at the token budget and carries OVERLAP_WORDS
    words forward instead.
    """
    if not para.strip():
        return []

    pieces: list[str] = []
    remaining = para.strip()

    while remaining:
        if token_count(remaining) <= MAX_CHUNK_TOKENS:
            pieces.append(remaining)
            break

        break_char = _find_sentence_break_in_window(
            remaining, MAX_CHUNK_TOKENS, SENTENCE_SEARCH_WINDOW_TOKENS
        )

        if break_char is not None:
            piece = remaining[:break_char].strip()
            tail = remaining[break_char:].strip()
            remaining = _prepend_overlap(piece, tail, SENTENCE_BREAK_OVERLAP_WORDS)
        else:
            piece, remaining = _hard_cut_to_token_budget(remaining)

        pieces.append(piece)

    return [p for p in pieces if p]


def _split_table_block(block: _TableBlock) -> list[_KnownSpanChunk]:
    """
    Splits an over-long table by row groups (never mid-row), repeating the
    header on every piece so each is self-describing. Page range is known
    exactly from extraction, so no anchor-search is needed downstream.
    """
    full_markdown = _table_to_markdown(block.header, block.rows)

    if token_count(full_markdown) <= MAX_TABLE_CHUNK_TOKENS:
        pieces_md = [full_markdown]
    else:
        pieces_md = []
        current_rows: list[list[str]] = []
        for row in block.rows:
            candidate_rows = current_rows + [row]
            candidate_md = _table_to_markdown(block.header, candidate_rows)
            if token_count(candidate_md) > MAX_TABLE_CHUNK_TOKENS and current_rows:
                pieces_md.append(_table_to_markdown(block.header, current_rows))
                current_rows = [row]
            else:
                current_rows = candidate_rows
        if current_rows:
            pieces_md.append(_table_to_markdown(block.header, current_rows))
        if not pieces_md:
            pieces_md = [full_markdown]

    return [
        _KnownSpanChunk(text=md, page_start=block.page, page_end=block.page, end_char=block.end_char)
        for md in pieces_md
    ]


def _chunk_document(full_text: str, headings: list[_Heading], tables: list[_Table]) -> list:
    blocks = _build_blocks(full_text, headings, tables)
    top_level_headings = {h.text for h in headings if h.level == 1}

    final_chunks: list = []
    pending_parts: list[str] = []

    def pending_token_count() -> int:
        return token_count("\n\n".join(pending_parts)) if pending_parts else 0

    def flush_pending():
        if pending_parts:
            final_chunks.append("\n\n".join(pending_parts))
            pending_parts.clear()

    for block in blocks:
        if isinstance(block, _TableBlock):
            # A table always starts fresh and stands alone — never shares a
            # chunk with surrounding prose.
            flush_pending()
            final_chunks.extend(_split_table_block(block))
            continue

        body = block.text
        if not body:
            continue

        # A top-level heading always starts a fresh chunk — never merges
        # backward into whatever was accumulating before it.
        if block.level == 1 and pending_parts:
            flush_pending()

        tagged = f"{block.heading}\n{body}" if block.heading else body

        if token_count(tagged) > MAX_CHUNK_TOKENS:
            if pending_parts:
                combined_body = "\n\n".join(pending_parts + [tagged])
                pending_parts.clear()
            else:
                combined_body = tagged
            final_chunks.extend(_split_long_text(combined_body))
            continue

        pending_parts.append(tagged)

        if pending_token_count() >= MIN_CHUNK_TOKENS:
            if pending_token_count() > MAX_CHUNK_TOKENS:
                combined = "\n\n".join(pending_parts)
                pending_parts.clear()
                final_chunks.extend(_split_long_text(combined))
            else:
                flush_pending()

    if pending_parts:
        remainder = "\n\n".join(pending_parts)
        if (
            final_chunks
            and isinstance(final_chunks[-1], str)
            and token_count(final_chunks[-1] + "\n\n" + remainder) <= MAX_CHUNK_TOKENS
        ):
            final_chunks[-1] = final_chunks[-1] + "\n\n" + remainder
        else:
            final_chunks.append(remainder)

    return _merge_undersized_chunks(final_chunks, top_level_headings)


def _merge_undersized_chunks(chunks: list, top_level_headings: set[str]) -> list:
    """
    Post-pass: no chunk should ship below MIN_CHUNK_TOKENS, EXCEPT a chunk
    that starts with a top-level heading, or a table chunk — those
    boundaries are never crossed, even if it leaves an undersized chunk.
    Undersized non-boundary chunks are merged forward when possible,
    backward otherwise.
    """
    if not chunks:
        return chunks

    def starts_with_top_heading(chunk) -> bool:
        if isinstance(chunk, _KnownSpanChunk):
            return False
        first_line = chunk.split("\n", 1)[0].strip()
        return first_line in top_level_headings

    def is_protected(chunk) -> bool:
        return isinstance(chunk, _KnownSpanChunk) or starts_with_top_heading(chunk)

    work = list(chunks)
    result: list = []

    while work:
        current = work.pop(0)

        if isinstance(current, _KnownSpanChunk) or token_count(current) >= MIN_CHUNK_TOKENS:
            result.append(current)
            continue

        merged = False

        # Merge forward, but never INTO a chunk that starts a new top-level
        # section or is a table.
        if work and not is_protected(work[0]):
            nxt = work.pop(0)
            combined = current + "\n\n" + nxt
            if token_count(combined) > MAX_CHUNK_TOKENS:
                resplit = _split_long_text(combined)
                if resplit:
                    result.extend(resplit[:-1])
                    work.insert(0, resplit[-1])
            else:
                work.insert(0, combined)
            merged = True

        # Merge backward, but only if `current` isn't itself a fresh
        # top-level section, and the previous chunk isn't a table.
        elif result and not starts_with_top_heading(current) and not isinstance(result[-1], _KnownSpanChunk):
            combined = result[-1] + "\n\n" + current
            if token_count(combined) > MAX_CHUNK_TOKENS:
                resplit = _split_long_text(combined)
                result.pop()
                result.extend(resplit)
            else:
                result[-1] = combined
            merged = True

        if not merged:
            # Can't merge without crossing a protected boundary — keep it,
            # even undersized.
            result.append(current)

    return result
