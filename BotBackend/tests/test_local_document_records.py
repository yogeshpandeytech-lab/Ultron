"""Without a .NET document server, delete/restore must work on the local vector store alone."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.config import settings
from app.core.exceptions import ProviderError, ValidationError
from app.services.routes.document_service import DocumentService


def _service(monkeypatch):
    monkeypatch.setattr(settings, "DOTNET_API_BASE_URL", "")
    store = MagicMock()
    payload = {"type": "chunk", "chunk_id": "c1", "doc_id": "d1", "text": "hello", "chunk_serial_no": 1}
    store.get_all_points = AsyncMock(return_value=[MagicMock(payload=payload)])
    store.soft_delete_by_doc_id = AsyncMock()
    store.restore_by_doc_id = AsyncMock()
    return DocumentService(MagicMock(), MagicMock(), MagicMock(), MagicMock(), store), store


@pytest.mark.asyncio
async def test_delete_and_restore_work_locally(monkeypatch) -> None:
    svc, store = _service(monkeypatch)
    assert (await svc.delete_document("d1"))["deletion_confirmed"] is True
    store.soft_delete_by_doc_id.assert_awaited_once_with("d1")
    assert (await svc.restore_document("d1"))["vector_store_synced"] is True


@pytest.mark.asyncio
async def test_missing_document_and_store_failure_are_errors(monkeypatch) -> None:
    svc, store = _service(monkeypatch)
    with pytest.raises(ValidationError):
        await svc.delete_document("nope")
    store.soft_delete_by_doc_id.side_effect = RuntimeError("down")
    with pytest.raises(ProviderError):
        await svc.delete_document("d1")


async def test_unreachable_dotnet_server_falls_back_to_local_store() -> None:
    import httpx

    from app.core.exceptions import ProviderError
    from app.providers.external.local_document_records import DotNetWithLocalFallback

    class Down:
        async def delete_document(self, doc_id: str) -> None:
            raise ProviderError("Failed to delete document") from httpx.ConnectError("refused")

        async def restore_document(self, doc_id: str) -> None:
            raise ProviderError("business failure")

    class Local:
        async def delete_document(self, doc_id: str) -> str:
            return f"local {doc_id}"

    records = DotNetWithLocalFallback(Down(), Local())
    assert await records.delete_document("d1") == "local d1"
    try:
        await records.restore_document("d1")
    except ProviderError as exc:
        assert "business" in str(exc)
    else:
        raise AssertionError("a refusal from a running server must not be hidden")


def test_windows_package_ids_become_app_names() -> None:
    from app.services.notification_drafts import friendly_app_name

    assert friendly_app_name("ScreenSketch_8wekyb3d8bbwe") == "Snipping Tool"
    assert friendly_app_name("Claude_pzs8sxrjxfjjc") == "Claude"
    assert friendly_app_name("VS Code") == "VS Code"
