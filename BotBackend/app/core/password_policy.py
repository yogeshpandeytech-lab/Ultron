"""Shared password policy used by every password-setting flow."""


def validate_password_strength(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    if not any(character.islower() for character in password):
        raise ValueError("Password must contain at least one lowercase letter")
    if not any(character.isupper() for character in password):
        raise ValueError("Password must contain at least one uppercase letter")
    if not any(character.isdigit() for character in password):
        raise ValueError("Password must contain at least one number")
    if not any(not character.isalnum() for character in password):
        raise ValueError("Password must contain at least one special character")
    return password
