import os
import time
import secrets
import base64
import hashlib
from typing import Optional
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:
    from argon2.low_level import hash_secret_raw, Type
    HAS_ARGON2 = True
except ImportError:
    HAS_ARGON2 = False


def derive_kek(secret_str: str, salt: bytes) -> bytes:
    """
    Derives a 256-bit Key Encryption Key (KEK) using Argon2id if available,
    falling back to memory-hard scrypt (built-in to Python standard library).
    """
    secret_bytes = secret_str.encode("utf-8")
    if HAS_ARGON2:
        return hash_secret_raw(
            secret=secret_bytes,
            salt=salt,
            time_cost=3,
            memory_cost=65536,  # 64 MB
            parallelism=1,
            hash_len=32,
            type=Type.ID,
        )
    else:
        # Standard library scrypt: 64MB memory, 32-byte key
        return hashlib.scrypt(
            password=secret_bytes,
            salt=salt,
            n=16384,
            r=8,
            p=1,
            maxmem=64 * 1024 * 1024,
            dklen=32,
        )


def wrap_dek(kek: bytes, dek: bytes) -> tuple[str, str]:
    """Wraps the DEK using AES-256-GCM. Returns (base64_nonce, base64_ciphertext)."""
    aesgcm = AESGCM(kek)
    nonce = secrets.token_bytes(12)
    ciphertext = aesgcm.encrypt(nonce, dek, b"owner_vault_dek")
    return (
        base64.b64encode(nonce).decode("utf-8"),
        base64.b64encode(ciphertext).decode("utf-8"),
    )


def unwrap_dek(kek: bytes, nonce_b64: str, ciphertext_b64: str) -> bytes:
    """Unwraps the DEK using AES-256-GCM. Raises Exception on invalid KEK/passphrase."""
    nonce = base64.b64decode(nonce_b64)
    ciphertext = base64.b64decode(ciphertext_b64)
    aesgcm = AESGCM(kek)
    return aesgcm.decrypt(nonce, ciphertext, b"owner_vault_dek")


def generate_recovery_code() -> str:
    """Generates a secure 32-character recovery code grouped for readability."""
    raw = secrets.token_hex(16).upper()
    return f"RC-{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:24]}-{raw[24:28]}-{raw[28:32]}"


class MemoryVault:
    """
    Singleton in-memory vault storing the unwrapped DEK.
    Zeroizes and locks automatically after an idle timeout.
    """
    _instance: Optional["MemoryVault"] = None

    def __init__(self, idle_timeout_seconds: int = 1800):
        self._dek: Optional[bytearray] = None
        self._last_accessed: float = 0.0
        self.idle_timeout_seconds: int = idle_timeout_seconds

    @classmethod
    def get_instance(cls) -> "MemoryVault":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def set_dek(self, dek: bytes) -> None:
        self._dek = bytearray(dek)
        self._last_accessed = time.time()

    def get_dek(self) -> Optional[bytes]:
        if self._dek is None:
            return None
        if time.time() - self._last_accessed > self.idle_timeout_seconds:
            self.lock()
            return None
        self._last_accessed = time.time()
        return bytes(self._dek)

    def is_unlocked(self) -> bool:
        return self.get_dek() is not None

    def lock(self) -> None:
        if self._dek is not None:
            # Overwrite memory before clearing
            for i in range(len(self._dek)):
                self._dek[i] = 0
            self._dek = None
        self._last_accessed = 0.0

