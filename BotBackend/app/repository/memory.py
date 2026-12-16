"""In-memory stores, workspace-scoped. Replace with SQLAlchemy repos later —
services depend only on these functions' signatures (all take workspace_id)."""
from app.models.chat import ChatSession
from app.models.document import Document


class SessionStore:
    def __init__(self) -> None:
        self._db: dict[str, ChatSession] = {}

    async def get(self, workspace_id: str, session_id: str) -> ChatSession | None:
        s = self._db.get(session_id)
        return s if s and s.workspace_id == workspace_id else None   # tenancy filter

    async def save(self, session: ChatSession) -> None:
        self._db[session.id] = session


class DocumentStore:
    def __init__(self) -> None:
        self._db: dict[str, Document] = {}

    async def save(self, doc: Document) -> None:
        self._db[doc.id] = doc

    async def list(self, workspace_id: str) -> list[Document]:
        return [d for d in self._db.values() if d.workspace_id == workspace_id]


sessions_store = SessionStore()
documents_store = DocumentStore()


# ---------------- auth + usage stores ----------------
from app.models.workspace import User, Workspace  # noqa: E402


class WorkspaceStore:
    def __init__(self) -> None:
        self._ws: dict[str, Workspace] = {}
        self._users_by_email: dict[str, User] = {}

    async def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._ws.get(workspace_id)

    async def get_user_by_email(self, email: str) -> User | None:
        return self._users_by_email.get(email.lower())

    async def create(self, workspace: Workspace, user: User) -> None:
        self._ws[workspace.id] = workspace
        self._users_by_email[user.email.lower()] = user


class UsageStore:
    """Monthly message counter per workspace. Memory impl; Redis impl mirrors it."""
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    @staticmethod
    def _key(workspace_id: str, period: str) -> str:
        return f"{workspace_id}:{period}"

    async def increment(self, workspace_id: str, period: str) -> int:
        k = self._key(workspace_id, period)
        self._counts[k] = self._counts.get(k, 0) + 1
        return self._counts[k]

    async def current(self, workspace_id: str, period: str) -> int:
        return self._counts.get(self._key(workspace_id, period), 0)


workspaces_store = WorkspaceStore()
usage_store = UsageStore()
