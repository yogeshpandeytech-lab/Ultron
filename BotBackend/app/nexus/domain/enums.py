from enum import Enum


class NexusRisk(str, Enum):
    SAFE = "safe"
    SENSITIVE = "sensitive"
    DANGEROUS = "dangerous"


class NexusCommandStatus(str, Enum):
    CREATED = "created"
    WAITING_CONFIRMATION = "waiting_confirmation"
    SENT = "sent"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"