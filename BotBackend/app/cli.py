import argparse
import asyncio
import getpass
import logging
import os
from pathlib import Path
import secrets
import sys
from typing import Callable, Optional

from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.vault import MemoryVault, derive_kek, generate_recovery_code, wrap_dek
from app.db.session import SessionMaker
from app.db.tables import (
    Chat,
    Client,
    Contact,
    ContactDate,
    Email,
    Features,
    MemoryAuditLog,
    OwnerPersona,
    OwnerPrivacySettings,
    OwnerVault,
    RefreshToken,
    User,
)

logger = logging.getLogger(__name__)


async def create_owner_cmd(
    email: str,
    name: str = "Ultron Owner",
    session_maker=None,
    getpass_func: Optional[Callable[[str], str]] = None,
) -> bool:
    gp_fn = getpass_func or getpass.getpass
    password = gp_fn("Enter master password for Ultron Owner: ")
    confirm = gp_fn("Confirm master password: ")
    if password != confirm:
        print("Error: Passwords do not match.")
        return False

    if len(password) < 8:
        print("Error: Password must be at least 8 characters long.")
        return False

    sm = session_maker or SessionMaker
    async with sm() as session:
        # Check if owner already exists
        result = await session.execute(select(User).where(User.role == 4))
        existing_owner = result.scalars().first()
        if existing_owner:
            print(f"Error: An owner account already exists ({existing_owner.email}).")
            return False

        # Hash password
        password_hash = hash_password(password)

        # Create user with role 4 (Admin / Owner)
        owner = User(
            email=email.strip().lower(),
            name=name.strip(),
            Password=password_hash,
            role=4,
            is_guest=False,
            is_deleted=False,
        )
        session.add(owner)
        await session.flush()

        # Generate Data Encryption Key (DEK)
        dek = secrets.token_bytes(32)

        # Passphrase KEK & wrapping
        passphrase_salt = secrets.token_bytes(16)
        passphrase_kek = derive_kek(password, passphrase_salt)
        dek_nonce, wrapped_dek = wrap_dek(passphrase_kek, dek)

        # Recovery code KEK & wrapping
        recovery_code = generate_recovery_code()
        recovery_salt = secrets.token_bytes(16)
        recovery_kek = derive_kek(recovery_code, recovery_salt)
        rec_nonce, wrapped_dek_recovery = wrap_dek(recovery_kek, dek)

        vault = OwnerVault(
            user_id=owner.id,
            salt=passphrase_salt.hex(),
            wrapped_dek=wrapped_dek,
            dek_nonce=dek_nonce,
            recovery_salt=recovery_salt.hex(),
            wrapped_dek_recovery=wrapped_dek_recovery,
            recovery_nonce=rec_nonce,
        )
        session.add(vault)
        session.add(OwnerPersona(owner_id=owner.id))
        session.add(OwnerPrivacySettings(user_id=owner.id))
        await session.commit()

        print("\n" + "=" * 80)
        print("ULTRON OWNER ACCOUNT INITIALIZED SUCCESSFULLY")
        print("=" * 80)
        print(f"Owner Email:        {owner.email}")
        print(f"Owner Name:         {owner.name}")
        print("Role:               Owner / Admin (4)")
        print("\n" + "-" * 80)
        print("ONE-TIME EMERGENCY RECOVERY CODE (SAVE THIS SECURELY):")
        print(f"  {recovery_code}")
        print("-" * 80)
        print("IMPORTANT SAFETY NOTICE:")
        print("  - This recovery code is displayed ONLY ONCE and cannot be recovered.")
        print("  - It is used to unwrap your Data Encryption Key if you forget your master password.")
        print("  - If you lose BOTH your password and this recovery code, all encrypted")
        print("    personal data is PERMANENTLY AND MATHEMATICALLY UNRECOVERABLE.")
        print("=" * 80 + "\n")
        return True


async def reset_owner_cmd(
    email: Optional[str] = None,
    name: str = "Ultron Owner",
    session_maker=None,
    redis_client=None,
    qdrant_client=None,
    upload_dirs: Optional[list[Path]] = None,
    prompt_input_func: Optional[Callable[[str], str]] = None,
    getpass_func: Optional[Callable[[str], str]] = None,
) -> bool:
    """
    Wipes all personal data (users, vault, contacts, chat history, Redis keys,
    local Qdrant collections, and uploaded files), then creates a new owner account.
    Requires typing the exact confirmation phrase: 'DELETE ALL MY DATA'.
    """
    input_fn = prompt_input_func or input
    gp_fn = getpass_func or getpass.getpass

    print("\n" + "!" * 80)
    print("CRITICAL WARNING: RESET ULTRON PERSONAL DATA")
    print("!" * 80)
    print("This operation will PERMANENTLY WIPE:")
    print("  - All users, credentials, and encrypted vault keys")
    print("  - All personal contacts, dates, notes, and zero-PII audit logs")
    print("  - All chat history, transcripts, and summaries")
    print("  - All Redis auth, session, rate-limit, and nexus keys")
    print("  - All local Qdrant vectors and collections")
    print("  - All uploaded personal files")
    print("\nThis action is IRREVERSIBLE.")
    print("To confirm, type the exact phrase: DELETE ALL MY DATA")
    print("!" * 80 + "\n")

    confirmation = input_fn("Enter confirmation phrase: ")
    if confirmation.strip() != "DELETE ALL MY DATA":
        print("\nAborted: Confirmation phrase did not match. No data was deleted.\n")
        return False

    # Safety assertion: if running inside automated tests and session_maker was not overridden,
    # strictly forbid running against jarvis_personal_db!
    from app.config import settings
    if os.environ.get("PYTEST_CURRENT_TEST") and session_maker is None:
        raise RuntimeError("SAFETY VIOLATION: Cannot run reset-owner against production personal DB during tests!")

    # Exact tables and project Redis prefixes wiped
    wiped_tables = [
        "client.contact_dates",
        "client.contacts",
        "client.memory_audit_logs",
        "chat.user_bot_chat",
        "auth.refresh_tokens",
        "owner.vault",
        "owner.persona",
        "owner.privacy_settings",
        "client.emails",
        "client.detected_clients",
        "master.features (all wiped; default active features re-seeded)",
        "chat.users",
    ]
    exact_redis_prefixes = [
        "nexus:*",
        "chat_history:*",
        "chat_summary:*",
        "lead_captured:*",
        "anger_count:*",
        "agent_feature_is_active:*",
        "auth:*",
        "vault:*",
        "ratelimit:*",
        "memory:*",
        "nudge:*",
    ]

    # 1. Database Wipe
    sm = session_maker or SessionMaker
    async with sm() as session:
        # Delete dependent child tables first
        await session.execute(delete(ContactDate))
        await session.execute(delete(Contact))
        await session.execute(delete(MemoryAuditLog))
        await session.execute(delete(Chat))
        await session.execute(delete(RefreshToken))
        await session.execute(delete(OwnerVault))
        await session.execute(delete(OwnerPersona))
        await session.execute(delete(OwnerPrivacySettings))
        await session.execute(delete(Email))
        await session.execute(delete(Client))
        await session.execute(delete(Features))
        await session.execute(delete(User))

        # Re-seed default features in master.features
        session.add(Features(feature_name="nexus.chat", is_active=True, user_id=None))
        session.add(Features(feature_name="nexus.realtime", is_active=True, user_id=None))
        await session.commit()

    print("\n[WIPE REPORT]")
    print("1. Database Tables Wiped:")
    for tbl in wiped_tables:
        print(f"   - {tbl}")
    print("   Default features re-seeded: nexus.chat (active), nexus.realtime (active)")

    # 2. Memory Vault Wipe (in-memory zeroization and lock)
    MemoryVault.get_instance().lock()
    print("2. Memory Vault: in-memory DEK zeroized and locked.")

    # 3. Redis Keys Wipe
    r = redis_client
    if r is None:
        try:
            from app.core.redis_client import get_redis
            r = get_redis()
        except Exception as exc:
            logger.warning("Redis client unavailable during reset: %s", exc)

    if r is not None:
        deleted_count = 0
        for pattern in exact_redis_prefixes:
            try:
                keys = await r.keys(pattern)
                if keys:
                    deleted_count += await r.delete(*keys)
            except Exception as exc:
                logger.warning("Error deleting Redis keys for pattern '%s': %s", pattern, exc)
        print(f"3. Redis Key Prefixes Wiped ({deleted_count} keys removed across configured DB index):")
        for pref in exact_redis_prefixes:
            print(f"   - {pref}")

    # 4. Local Qdrant Wipe
    q = qdrant_client
    if q is None:
        try:
            from app.core.qdrant_client import get_qdrant_client
            q = get_qdrant_client()
        except Exception as exc:
            logger.warning("Qdrant client unavailable during reset: %s", exc)

    if q is not None:
        try:
            cols = await q.get_collections()
            for col in cols.collections:
                await q.delete_collection(col.name)
        except Exception as exc:
            logger.warning("Error wiping Qdrant collections: %s", exc)

    # 5. Uploaded Files Wipe
    target_upload_dirs = upload_dirs if upload_dirs is not None else [
        Path("data/uploads"),
        Path("uploads"),
    ]
    for d in target_upload_dirs:
        p = Path(d)
        if p.exists() and p.is_dir():
            for item in p.glob("*"):
                if item.is_file():
                    try:
                        item.unlink()
                    except Exception as exc:
                        logger.warning("Failed to delete uploaded file %s: %s", item, exc)

    # 6. Create New Owner Account
    if not email:
        email = input_fn("Enter email for new Ultron Owner: ").strip()

    if not email:
        print("Error: Email is required.")
        return False

    password = gp_fn("Enter master password for new Ultron Owner: ")
    confirm_pw = gp_fn("Confirm master password: ")
    if password != confirm_pw:
        print("Error: Passwords do not match.")
        return False

    if len(password) < 8:
        print("Error: Password must be at least 8 characters long.")
        return False

    async with sm() as session:
        password_hash = hash_password(password)
        owner = User(
            email=email.strip().lower(),
            name=name.strip(),
            Password=password_hash,
            role=4,
            is_guest=False,
            is_deleted=False,
        )
        session.add(owner)
        await session.flush()

        dek = secrets.token_bytes(32)
        passphrase_salt = secrets.token_bytes(16)
        passphrase_kek = derive_kek(password, passphrase_salt)
        dek_nonce, wrapped_dek = wrap_dek(passphrase_kek, dek)

        recovery_code = generate_recovery_code()
        recovery_salt = secrets.token_bytes(16)
        recovery_kek = derive_kek(recovery_code, recovery_salt)
        rec_nonce, wrapped_dek_recovery = wrap_dek(recovery_kek, dek)

        vault_entry = OwnerVault(
            user_id=owner.id,
            salt=passphrase_salt.hex(),
            wrapped_dek=wrapped_dek,
            dek_nonce=dek_nonce,
            recovery_salt=recovery_salt.hex(),
            wrapped_dek_recovery=wrapped_dek_recovery,
            recovery_nonce=rec_nonce,
        )
        session.add(vault_entry)
        session.add(OwnerPersona(owner_id=owner.id))
        session.add(OwnerPrivacySettings(user_id=owner.id))
        await session.commit()

        print("\n" + "=" * 80)
        print("ULTRON OWNER RESET COMPLETED SUCCESSFULLY")
        print("=" * 80)
        print(f"New Owner Email:    {owner.email}")
        print(f"New Owner Name:     {owner.name}")
        print("Role:               Owner / Admin (4)")
        print("\n" + "-" * 80)
        print("ONE-TIME EMERGENCY RECOVERY CODE (SAVE THIS SECURELY):")
        print(f"  {recovery_code}")
        print("-" * 80)
        print("IMPORTANT SAFETY NOTICE:")
        print("  - This recovery code is displayed ONLY ONCE and cannot be recovered.")
        print("  - It is used to unwrap your Data Encryption Key if you forget your master password.")
        print("  - If you lose BOTH your password and this recovery code, all encrypted")
        print("    personal data is PERMANENTLY AND MATHEMATICALLY UNRECOVERABLE.")
        print("=" * 80 + "\n")
        return True


def main():
    parser = argparse.ArgumentParser(description="Ultron Personal Assistant Administrative CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    owner_parser = subparsers.add_parser("create-owner", help="Bootstrap the single owner account")
    owner_parser.add_argument("--email", required=True, help="Owner email address")
    owner_parser.add_argument("--name", default="Ultron Owner", help="Owner display name")

    reset_parser = subparsers.add_parser("reset-owner", help="Wipe all personal data and recreate the single owner account")
    reset_parser.add_argument("--email", required=False, help="Owner email address (prompted if omitted)")
    reset_parser.add_argument("--name", default="Ultron Owner", help="Owner display name")

    args = parser.parse_args()
    if args.command == "create-owner":
        success = asyncio.run(create_owner_cmd(args.email, args.name))
        if not success:
            sys.exit(1)
    elif args.command == "reset-owner":
        success = asyncio.run(reset_owner_cmd(args.email, args.name))
        if not success:
            sys.exit(1)


if __name__ == "__main__":
    main()
