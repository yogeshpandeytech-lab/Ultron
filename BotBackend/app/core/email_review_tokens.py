# app/core/review_tokens.py
import hashlib
import hmac

from app.config import settings


def generate_review_token(email_id: int) -> str:
    msg = str(email_id).encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()


def verify_review_token(email_id: int, token: str) -> bool:
    expected = generate_review_token(email_id)
    return hmac.compare_digest(expected, token)