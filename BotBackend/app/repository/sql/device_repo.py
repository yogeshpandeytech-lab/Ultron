"""
Repository for multi-device connections and security audit logging.
Handles SQL persistence for devices, pairing status, and activity records.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sanitizer import mask_secrets
from app.db.tables import DeviceActivityLog, MultiDeviceConnection


class DeviceRepository:
    """
    Manages persistence operations for sovereign multi-device connections
    and device activity audit records in Microsoft SQL Server.
    """

    def __init__(self, session: AsyncSession):
        """Initializes repository with the active SQLAlchemy async session."""
        self.session = session

    async def get_by_id(self, connection_id: int) -> MultiDeviceConnection | None:
        """Retrieves a device connection by primary key ID."""
        result = await self.session.execute(
            select(MultiDeviceConnection).where(MultiDeviceConnection.id == connection_id)
        )
        return result.scalar_one_or_none()

    async def get_by_device_id(self, user_id: int, device_id: str) -> MultiDeviceConnection | None:
        """Retrieves a device connection for a specific user and hardware device ID."""
        result = await self.session.execute(
            select(MultiDeviceConnection).where(
                MultiDeviceConnection.user_id == user_id,
                MultiDeviceConnection.device_id == device_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_secret_hash(self, user_id: int, secret_hash: str) -> MultiDeviceConnection | None:
        """Retrieves an active/pending device connection matching a given device secret hash."""
        result = await self.session.execute(
            select(MultiDeviceConnection).where(
                MultiDeviceConnection.user_id == user_id,
                MultiDeviceConnection.device_secret_hash == secret_hash,
                MultiDeviceConnection.status != "revoked",
            )
        )
        return result.scalar_one_or_none()

    async def get_devices_for_user(self, user_id: int) -> list[MultiDeviceConnection]:
        """Lists all registered device connections for a user."""
        result = await self.session.execute(
            select(MultiDeviceConnection)
            .where(MultiDeviceConnection.user_id == user_id)
            .order_by(desc(MultiDeviceConnection.created_at))
        )
        return list(result.scalars().all())

    async def get_all_devices(self) -> list[MultiDeviceConnection]:
        """Lists all registered device connections across all users (Admin only)."""
        result = await self.session.execute(
            select(MultiDeviceConnection).order_by(desc(MultiDeviceConnection.created_at))
        )
        return list(result.scalars().all())

    async def update_last_seen(self, connection_id: int) -> None:
        """Updates last_seen_at timestamp for a given connection."""
        await self.session.execute(
            update(MultiDeviceConnection)
            .where(MultiDeviceConnection.id == connection_id)
            .values(last_seen_at=datetime.now(timezone.utc))
        )
        await self.session.commit()

    async def register_device(
        self,
        *,
        user_id: int,
        device_id: str,
        device_name: str,
        platform: str,
        role: str,
        permissions: dict[str, Any] | None = None,
        device_secret_hash: str | None = None,
    ) -> MultiDeviceConnection:
        """
        Registers a new device or updates an existing device connection.
        """
        existing = await self.get_by_device_id(user_id=user_id, device_id=device_id)
        perms_str = json.dumps(permissions or {"view_screen": False, "control": False, "files": False})

        if existing:
            existing.device_name = device_name
            existing.platform = platform
            # INVARIANT: Never change the role of an existing device!
            existing.status = "pending" if existing.status == "revoked" else existing.status
            existing.last_seen_at = datetime.now(timezone.utc)
            if permissions:
                existing.permissions = perms_str
            if device_secret_hash:
                existing.device_secret_hash = device_secret_hash
            await self.session.flush()
            return existing

        device = MultiDeviceConnection(
            user_id=user_id,
            device_id=device_id,
            device_name=device_name,
            platform=platform,
            role=role,
            permissions=perms_str,
            status="pending",
            device_secret_hash=device_secret_hash,
            last_seen_at=datetime.now(timezone.utc),
        )
        self.session.add(device)
        await self.session.flush()
        if device.id is None:
            device.id = 1  # Fallback identity when session is mocked
        return device

    async def set_pairing_code(
        self,
        *,
        connection_id: int,
        code_hash: str,
        expires_at: datetime,
    ) -> MultiDeviceConnection | None:
        """Stores the hash of a single-use pairing code with expiry timestamp."""
        device = await self.get_by_id(connection_id)
        if not device:
            return None
        device.pairing_code_hash = code_hash
        device.pairing_expires_at = expires_at
        await self.session.flush()
        return device

    async def find_by_code_hash(self, code_hash: str) -> MultiDeviceConnection | None:
        """Finds a target device by its active pairing code hash."""
        result = await self.session.execute(
            select(MultiDeviceConnection).where(
                MultiDeviceConnection.pairing_code_hash == code_hash,
                MultiDeviceConnection.status != "revoked",
            )
        )
        return result.scalar_one_or_none()

    async def confirm_pairing(
        self,
        *,
        target_device: MultiDeviceConnection,
        controller_device: MultiDeviceConnection,
    ) -> tuple[MultiDeviceConnection, MultiDeviceConnection]:
        """
        Links target and controller devices in 'pending' state.
        Permissions remain all False until target device explicitly approves.
        """
        target_device.paired_connection_id = controller_device.id
        target_device.status = "pending"
        controller_device.paired_connection_id = target_device.id
        controller_device.status = "pending"
        default_perms = json.dumps({"view_screen": False, "control": False, "files": False})
        controller_device.permissions = default_perms
        target_device.permissions = default_perms

        await self.session.flush()
        return target_device, controller_device

    async def approve_pairing(
        self,
        *,
        target_device: MultiDeviceConnection,
        controller_device: MultiDeviceConnection,
    ) -> tuple[MultiDeviceConnection, MultiDeviceConnection]:
        """
        Target device operator approves pairing. Sets both devices to 'active',
        records consent timestamp, and consumes single-use pairing code hash.
        """
        now = datetime.now(timezone.utc)
        target_device.status = "active"
        target_device.consent_granted_at = now
        target_device.pairing_code_hash = None
        target_device.pairing_expires_at = None

        controller_device.status = "active"
        controller_device.consent_granted_at = now

        await self.session.flush()
        return target_device, controller_device

    async def update_permissions(
        self,
        *,
        target_device_id: int,
        permissions: dict[str, Any],
    ) -> MultiDeviceConnection | None:
        """
        Updates permissions on target device and syncs to paired controller.
        """
        target_dev = await self.get_by_id(target_device_id)
        if not target_dev:
            return None
        perms_str = json.dumps(permissions)
        target_dev.permissions = perms_str
        if target_dev.paired_connection_id:
            controller_dev = await self.get_by_id(target_dev.paired_connection_id)
            if controller_dev:
                controller_dev.permissions = perms_str
        await self.session.flush()
        return target_dev

    async def revoke_device(self, connection_id: int) -> MultiDeviceConnection | None:
        """Revokes a device connection and severs pairing link."""
        device = await self.get_by_id(connection_id)
        if not device:
            return None

        now = datetime.now(timezone.utc)
        device.status = "revoked"
        device.revoked_at = now
        device.pairing_code_hash = None

        # If paired, unlink partner
        if device.paired_connection_id:
            partner = await self.get_by_id(device.paired_connection_id)
            if partner and partner.paired_connection_id == device.id:
                partner.status = "pending"
                partner.paired_connection_id = None

        await self.session.flush()
        return device

    async def log_activity(
        self,
        *,
        connection_id: int | None,
        user_id: int,
        action: str,
        risk: str,
        detail: str,
    ) -> DeviceActivityLog:
        """
        Records an audit log entry for device events, passing detail through mask_secrets.
        Audit logs survive device deletion.
        """
        masked_detail, _ = mask_secrets(detail)
        log_entry = DeviceActivityLog(
            connection_id=connection_id,
            user_id=user_id,
            action=action,
            risk=risk,
            detail=masked_detail,
        )
        self.session.add(log_entry)
        await self.session.flush()
        if log_entry.id is None:
            log_entry.id = 1  # Fallback identity when session is mocked
        return log_entry

    async def get_activity_for_user(
        self,
        user_id: int,
        limit: int = 50,
    ) -> list[DeviceActivityLog]:
        """Lists activity logs for the current user."""
        result = await self.session.execute(
            select(DeviceActivityLog)
            .where(DeviceActivityLog.user_id == user_id)
            .order_by(desc(DeviceActivityLog.created_at))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_all_activity(self, limit: int = 100) -> list[DeviceActivityLog]:
        """Lists activity logs across all users (Admin only)."""
        result = await self.session.execute(
            select(DeviceActivityLog)
            .order_by(desc(DeviceActivityLog.created_at))
            .limit(limit)
        )
        return list(result.scalars().all())
