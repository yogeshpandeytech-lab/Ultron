from app.core.sanitizer import (
    _luhn_check,
    _verhoeff_check,
    describe_masking,
    mask_secrets,
)


def test_luhn_algorithm():
    # Valid 16-digit card (Luhn sum % 10 == 0)
    valid_card = "4532015112843229"
    assert _luhn_check(valid_card) is True
    assert _luhn_check("4532-0151-1284-3229") is True
    # Invalid check digit
    assert _luhn_check("4532015112843228") is False
    # All same digits should be rejected
    assert _luhn_check("0000000000000000") is False

def test_credit_card_masking():
    text = "Payment with card 4532-0151-1284-3229 expiring next year."
    masked, spans = mask_secrets(text)
    assert "4532-0151-1284-3229" not in masked
    assert "[REDACTED_CREDIT_CARD]" in masked
    assert "Payment with card [REDACTED_CREDIT_CARD] expiring next year." == masked
    assert len(spans) == 1
    assert spans[0]["type"] == "REDACTED_CREDIT_CARD"

def test_verhoeff_algorithm():
    # Aadhaar checksum test
    # e.g., 209823456783
    # Let's verify Verhoeff on a known valid number or calculate:
    # 218033785641
    assert _verhoeff_check("218033785641") is True
    assert _verhoeff_check("218033785642") is False

def test_pan_masking():
    text = "Here is my PAN: ABCDE1234F for tax purposes."
    masked, spans = mask_secrets(text)
    assert "[REDACTED_PAN]" in masked
    assert "ABCDE1234F" not in masked
    assert "Here is my PAN: [REDACTED_PAN] for tax purposes." == masked
    assert len(spans) == 1
    assert spans[0]["type"] == "REDACTED_PAN"

def test_pan_lowercase_masking():
    text = "tax pan is abcde1234f please submit"
    masked, spans = mask_secrets(text)
    assert "[REDACTED_PAN]" in masked
    assert "abcde1234f" not in masked
    assert len(spans) == 1

def test_spaced_and_dashed_credit_card():
    text_spaced = "card 4532 0151 1284 3229 on file"
    masked_sp, spans_sp = mask_secrets(text_spaced)
    assert "4532 0151 1284 3229" not in masked_sp
    assert "[REDACTED_CREDIT_CARD]" in masked_sp
    assert len(spans_sp) == 1

    text_dashed = "card 4532-0151-1284-3229 on file"
    masked_d, spans_d = mask_secrets(text_dashed)
    assert "4532-0151-1284-3229" not in masked_d
    assert "[REDACTED_CREDIT_CARD]" in masked_d
    assert len(spans_d) == 1

def test_spaced_and_dashed_aadhaar():
    text_spaced = "aadhaar number is 2180 3378 5641 thanks"
    masked_sp, spans_sp = mask_secrets(text_spaced)
    assert "2180 3378 5641" not in masked_sp
    assert "[REDACTED_AADHAAR]" in masked_sp
    assert len(spans_sp) == 1

    text_dashed = "aadhaar is 2180-3378-5641 verify"
    masked_d, spans_d = mask_secrets(text_dashed)
    assert "2180-3378-5641" not in masked_d
    assert "[REDACTED_AADHAAR]" in masked_d
    assert len(spans_d) == 1

def test_hinglish_password_phrase_masking():
    phrases = [
        ("mera password hai SuperSecretPass123 keep safe", "SuperSecretPass123"),
        ("bhai mera pass: MySecret999 mat share karna", "MySecret999"),
        ("apna password hai TopSecret! ok", "TopSecret!"),
        ("mera secret: SuperSecretKey456", "SuperSecretKey456"),
    ]
    for p, secret in phrases:
        masked, spans = mask_secrets(p)
        assert secret not in masked, f"Secret {secret} leaked in: {masked}"
        assert "[REDACTED_PASSWORD]" in masked
        assert len(spans) == 1
        desc = describe_masking(spans)
        assert secret not in desc
        assert "password" in desc.lower()

def test_api_keys_masking():
    part_gsk = "gsk_" + "1234567890abcdef1234567890abcdef"
    part_aiza = "AIza" + "SyD3xP4zQ8rT0vW2yB6nK9mJ7lH5gA1bC3e"
    text = f"{part_gsk} and {part_aiza}"
    masked, spans = mask_secrets(text)
    assert "gsk_" not in masked
    assert "AIza" not in masked
    assert masked == "[REDACTED_API_KEY] and [REDACTED_API_KEY]"
    assert len(spans) == 2

def test_password_phrase_masking():
    text = "Please note my password is SecretPassword123! and don't share it."
    masked, spans = mask_secrets(text)
    assert "SecretPassword123!" not in masked
    assert "Please note my password is [REDACTED_PASSWORD] and don't share it." == masked
    assert len(spans) == 1

def test_otp_with_context_vs_isolated():
    # Isolated 6 digits: should NOT be masked
    text_normal = "The order number is 482913 on the receipt."
    masked, spans = mask_secrets(text_normal)
    assert masked == text_normal
    assert len(spans) == 0

    # OTP with context: SHOULD be masked
    text_otp = "Your login otp is 482913 please use it."
    masked_otp, spans_otp = mask_secrets(text_otp)
    assert "482913" not in masked_otp
    assert "[REDACTED_OTP]" in masked_otp
    assert len(spans_otp) == 1

    # OTP suffix
    text_suffix = "482913 is your verification code"
    masked_suffix, _spans_suffix = mask_secrets(text_suffix)
    assert "482913" not in masked_suffix
    assert "[REDACTED_OTP]" in masked_suffix

def test_postal_pincode_not_masked():
    """Postal PIN codes, pincodes, and postal addresses must NOT be masked as OTP."""
    postal_samples = [
        "My office is in New Delhi, PIN code 110001 please deliver there.",
        "pincode is 110001 for delivery",
        "Delivery address: Flat 402, Sector 15, pin code 201301.",
        "Postal code 560001 is in Bangalore.",
    ]
    for sample in postal_samples:
        masked, spans = mask_secrets(sample)
        assert masked == sample, f"Postal PIN code was erroneously masked in: {sample} -> {masked}"
        assert len(spans) == 0

def test_atm_and_upi_pin_masked():
    """Security/authentication PINs (ATM, UPI, card, login) MUST be masked as OTP."""
    auth_samples = [
        ("my ATM pin is 4821 do not share", "4821"),
        ("card pin is 9934 on the back", "9934"),
        ("my upi pin is 123456 keep safe", "123456"),
        ("security pin is 7821", "7821"),
        ("my pin is 4821", "4821"),
        ("pin: 4821", "4821"),
        ("mera pin 4821 hai", "4821"),
        ("4821 is your otp", "4821"),
    ]
    for text, secret in auth_samples:
        masked, spans = mask_secrets(text)
        assert secret not in masked, f"Auth PIN '{secret}' was not masked in: {text}"
        assert "[REDACTED_OTP]" in masked
        assert len(spans) == 1

def test_describe_masking():
    text = "My PAN ABCDE1234F and OTP 123456"
    _masked, spans = mask_secrets(text)
    desc = describe_masking(spans)
    assert "pan" in desc.lower()
    assert "otp" in desc.lower()
    assert "ABCDE1234F" not in desc
    assert "123456" not in desc


def test_labels_ending_in_digits_are_not_one_time_codes():
    assert mask_secrets("The warehouse code is BLUE-4471.")[0] == "The warehouse code is BLUE-4471."
    assert mask_secrets("Your code is 4471")[0] == "Your code is [REDACTED_OTP]"
    assert mask_secrets("Your verification code is: 447192")[0] == "Your verification code is: [REDACTED_OTP]"
