"""
AES-256-GCM Cryptographic Service for Personal Column Encryption.

Per requirements:
- Cipher: AES-256-GCM
- Nonce: Random 12 bytes per encryption operation (os.urandom(12))
- AAD (Additional Authenticated Data): "table|column|row_id"
- Key: DEK retrieved from MemoryVault.get_instance()
- Vault Locked behavior: raises VaultLockedError (status_code=423)
"""

from __future__ import annotations

import base64
import os
from typing import Any, Optional
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

from app.core.vault import MemoryVault
from app.core.exceptions import VaultLockedError, DecryptionError


def build_aad(table: str, column: str, row_id: Any) -> bytes:
    """Builds canonical AAD string bytes: 'table|column|row_id'."""
    return f"{table}|{column}|{row_id}".encode("utf-8")


def encrypt_field(
    table: str,
    column: str,
    row_id: Any,
    plaintext: Optional[str],
    dek: Optional[bytes] = None,
) -> Optional[str]:
    """
    Encrypts plaintext using AES-256-GCM with AAD binding.
    Returns base64 encoded string containing (12-byte nonce + ciphertext + 16-byte tag).
    Returns None if plaintext is None.
    Raises VaultLockedError (HTTP 423) if DEK is unavailable.
    """
    if plaintext is None:
        return None

    if dek is None:
        dek = MemoryVault.get_instance().get_dek()
        if dek is None:
            raise VaultLockedError(
                "Memory vault is locked. Unlock the vault to encrypt personal data."
            )

    nonce = os.urandom(12)
    aad = build_aad(table, column, row_id)
    aesgcm = AESGCM(dek)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)

    # Output: 12-byte nonce prepended to ciphertext+tag, base64 encoded
    return base64.b64encode(nonce + ciphertext).decode("utf-8")


def decrypt_field(
    table: str,
    column: str,
    row_id: Any,
    payload_b64: Optional[str],
    dek: Optional[bytes] = None,
) -> Optional[str]:
    """
    Decrypts base64 encoded (nonce + ciphertext + tag) with AAD verification.
    Returns decrypted plaintext string, or None if payload_b64 is None.
    Raises VaultLockedError (HTTP 423) if DEK is unavailable.
    Raises DecryptionError (HTTP 400) on tampering, invalid key, or AAD mismatch.
    """
    if payload_b64 is None:
        return None

    if dek is None:
        dek = MemoryVault.get_instance().get_dek()
        if dek is None:
            raise VaultLockedError(
                "Memory vault is locked. Unlock the vault to access encrypted data."
            )

    try:
        raw = base64.b64decode(payload_b64)
    except Exception as exc:
        raise DecryptionError("Invalid base64 encoding in ciphertext.") from exc

    if len(raw) < 12 + 16:  # 12-byte nonce + minimum 16-byte tag
        raise DecryptionError("Ciphertext payload is too short.")

    nonce = raw[:12]
    ciphertext = raw[12:]
    aad = build_aad(table, column, row_id)
    aesgcm = AESGCM(dek)

    try:
        plaintext_bytes = aesgcm.decrypt(nonce, ciphertext, aad)
        return plaintext_bytes.decode("utf-8")
    except InvalidTag as exc:
        raise DecryptionError(
            "Decryption failed: cryptographic tag mismatch. Data may be corrupted, "
            "tampered with, bound to a different row/column, or decrypted with the wrong key."
        ) from exc
    except Exception as exc:
        raise DecryptionError(f"Decryption failed: {exc}") from exc

