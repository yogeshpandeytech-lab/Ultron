"""Background ingestion worker (stub). When file upload arrives:
API stores raw file + returns 202 -> this worker parses/chunks/indexes ->
flips document state to ready. Run: python -m app.workers.ingestion
Wire to Redis Streams / RQ / arq when real uploads land."""
