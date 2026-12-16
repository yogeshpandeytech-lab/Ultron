import base64
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.vault import MemoryVault
from app.core.crypto import encrypt_field, decrypt_field
from app.core.exceptions import VaultLockedError, DecryptionError


@pytest.fixture(autouse=True)
def clean_vault():
    vault = MemoryVault.get_instance()
    vault.lock()
    yield
    vault.lock()


def test_crypto_roundtrip():
    vault = MemoryVault.get_instance()
    test_dek = AESGCM.generate_key(bit_length=256)
    vault.set_dek(test_dek)

    table = "client.contacts"
    col = "notes_encrypted"
    row_id = "c1234-5678"
    secret_text = "Important personal note: met at coffee shop on 5th avenue."

    ciphertext_b64 = encrypt_field(table, col, row_id, secret_text)
    assert ciphertext_b64 is not None
    assert ciphertext_b64 != secret_text

    decrypted = decrypt_field(table, col, row_id, ciphertext_b64)
    assert decrypted == secret_text


def test_crypto_vault_locked():
    vault = MemoryVault.get_instance()
    assert not vault.is_unlocked()

    with pytest.raises(VaultLockedError) as exc_info:
        encrypt_field("client.contacts", "notes_encrypted", "row1", "secret")
    assert exc_info.value.status_code == 423

    with pytest.raises(VaultLockedError) as exc_info:
        decrypt_field("client.contacts", "notes_encrypted", "row1", "some_base64")
    assert exc_info.value.status_code == 423


def test_crypto_tamper_detection():
    vault = MemoryVault.get_instance()
    test_dek = AESGCM.generate_key(bit_length=256)
    vault.set_dek(test_dek)

    table = "client.contacts"
    col = "notes_encrypted"
    row_id = "row-42"
    plaintext = "Sensitive medical notes."

    ciphertext_b64 = encrypt_field(table, col, row_id, plaintext)
    raw = bytearray(base64.b64decode(ciphertext_b64))

    # Flip a bit in the ciphertext / tag region
    raw[-1] ^= 0x01
    tampered_b64 = base64.b64encode(raw).decode("utf-8")

    with pytest.raises(DecryptionError):
        decrypt_field(table, col, row_id, tampered_b64)


def test_crypto_aad_transplantation_defense():
    """Ciphertext transplanted to another row or column must fail decryption."""
    vault = MemoryVault.get_instance()
    test_dek = AESGCM.generate_key(bit_length=256)
    vault.set_dek(test_dek)

    table = "client.contacts"
    col = "notes_encrypted"
    row_id_1 = "row-100"
    row_id_2 = "row-200"

    ciphertext_b64 = encrypt_field(table, col, row_id_1, "Note for contact 100")

    # Decrypting under row_id_2 must fail
    with pytest.raises(DecryptionError):
        decrypt_field(table, col, row_id_2, ciphertext_b64)

    # Decrypting under different column name must fail
    with pytest.raises(DecryptionError):
        decrypt_field(table, "other_column", row_id_1, ciphertext_b64)

    # Decrypting under different table name must fail
    with pytest.raises(DecryptionError):
        decrypt_field("other_table", col, row_id_1, ciphertext_b64)


def test_crypto_wrong_key_fails():
    vault = MemoryVault.get_instance()
    key1 = AESGCM.generate_key(bit_length=256)
    key2 = AESGCM.generate_key(bit_length=256)

    vault.set_dek(key1)
    ciphertext_b64 = encrypt_field("client.contacts", "notes", "r1", "classified information")

    # Switch vault to key2
    vault.set_dek(key2)
    with pytest.raises(DecryptionError):
        decrypt_field("client.contacts", "notes", "r1", ciphertext_b64)


def test_crypto_ciphertext_copied_between_contacts_fails_to_decrypt():
    """Show that ciphertext copied from contact A to contact B fails to decrypt due to AAD row_id binding."""
    vault = MemoryVault.get_instance()
    vault.set_dek(AESGCM.generate_key(256))

    contact_a_id = 101
    contact_b_id = 202
    table = "client.contacts"
    col = "notes_encrypted"

    # Encrypt notes bound to contact A's row_id
    ciphertext_a = encrypt_field(table, col, contact_a_id, "Secret notes belonging to contact A")

    # Decrypting under contact A succeeds
    assert decrypt_field(table, col, contact_a_id, ciphertext_a) == "Secret notes belonging to contact A"

    # Decrypting that same ciphertext under contact B's row_id fails
    with pytest.raises(DecryptionError):
        decrypt_field(table, col, contact_b_id, ciphertext_a)


def test_mask_secrets_preserves_phone_and_pin_code_and_masks_card():
    from app.core.sanitizer import mask_secrets

    # 1. Normal phone number & Indian postal PIN code preserved
    safe_note = "Call +91 9876543210 or +1 (555) 234-5678, deliver to PIN code 560001 Bangalore."
    cleaned, spans = mask_secrets(safe_note)
    assert cleaned == safe_note
    assert len(spans) == 0

    # 2. Luhn card and OTP masked and reported
    sensitive_note = "Charge card 4532 0151 1283 0366 using OTP 839201 for payment."
    masked, spans = mask_secrets(sensitive_note)
    assert "4532" not in masked
    assert "839201" not in masked
    assert "[REDACTED_CREDIT_CARD]" in masked
    assert "[REDACTED_OTP]" in masked
    assert len(spans) == 2



@pytest.mark.asyncio
async def test_create_contact_vault_locked_raises_423_leaves_no_row_and_no_audit():
    from unittest.mock import AsyncMock, MagicMock
    from app.api.v1.contacts import create_contact, ContactCreate

    vault = MemoryVault.get_instance()
    vault.lock()
    assert not vault.is_unlocked()

    mock_db = MagicMock()
    mock_db.add = MagicMock()
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()

    payload = ContactCreate(name="Locked Test", notes="Secret notes while locked")

    with pytest.raises(VaultLockedError) as exc_info:
        await create_contact(payload=payload, db=mock_db, current_user={"user_id": 1, "role": "admin"})

    assert exc_info.value.status_code == 423
    assert mock_db.add.call_count == 0
    assert mock_db.flush.call_count == 0
    assert mock_db.commit.call_count == 0
