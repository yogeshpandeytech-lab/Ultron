import uuid
from dataclasses import dataclass, field

PLAN_LIMITS = {"free": 500, "pro": 10_000, "enterprise": 1_000_000}   # messages/month


@dataclass
class Workspace:
    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    plan: str = "free"

    @property
    def monthly_message_limit(self) -> int:
        return PLAN_LIMITS.get(self.plan, PLAN_LIMITS["free"])


@dataclass
class User:
    email: str
    password_hash: str
    workspace_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
