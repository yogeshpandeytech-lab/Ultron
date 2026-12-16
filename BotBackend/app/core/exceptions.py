"""
Application-wide custom exception hierarchy.

This is the SINGLE source of truth for all custom application exceptions.

Rules:
    - All custom exceptions inherit from AppException.
    - Do not define custom exceptions in other files.
    - HTTP response handling belongs to app.api.errors.
    - Response formatting belongs to ResponseHandler.
    - Business/service/router code should raise these exceptions.
"""

from __future__ import annotations


# ============================================================
# Base Exception
# ============================================================

class AppException(Exception):
    """
    Base exception for all application-specific errors.

    Attributes:
        message:
            Human-readable message safe to expose to the client.

        status_code:
            HTTP status code associated with the exception.

        error_code:
            Stable machine-readable identifier used by frontend,
            logging, monitoring, and API consumers.

        details:
            Optional structured information about the error.

        headers:
            Optional HTTP headers such as Retry-After or
            WWW-Authenticate.
    """

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"
    default_message: str = "An internal error occurred"

    def __init__(
        self,
        message: str | None = None,
        status_code: int | None = None,
        error_code: str | None = None,
        details: dict | None = None,
        headers: dict | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.status_code = status_code or self.status_code
        self.error_code = error_code or self.error_code
        self.details = details or {}
        self.headers = headers or {}

        super().__init__(self.message)

    def __str__(self) -> str:
        return (
            f"{self.error_code}: "
            f"{self.message} "
            f"(HTTP {self.status_code})"
        )

    def to_dict(self) -> dict:
        """
        Convert the exception into a standard dictionary.

        ResponseHandler is responsible for the actual HTTP response.
        """
        return {
            "error": {
                "message": self.message,
                "error_code": self.error_code,
                "status_code": self.status_code,
                "details": self.details,
            }
        }


# ============================================================
# Infrastructure / System Errors
# ============================================================

class DatabaseError(AppException):
    status_code = 503
    error_code = "DATABASE_ERROR"
    default_message = "Database operation failed"


class MSSQLError(DatabaseError):
    status_code = 503
    error_code = "MSSQL_ERROR"
    default_message = "Database operation failed"


class CacheError(AppException):
    status_code = 503
    error_code = "CACHE_ERROR"
    default_message = "Cache operation failed"


class ProviderError(AppException):
    """
    Generic Deepgram/external provider error.
    """

    status_code = 502
    error_code = "PROVIDER_ERROR"
    default_message = "External service provider error."


class ProviderTimeoutError(ProviderError):
    """
    Deepgram did not respond within the configured timeout.
    """

    status_code = 504
    error_code = "PROVIDER_TIMEOUT"
    default_message = "The transcription service took too long to respond."


class ProviderConnectionError(ProviderError):
    """
    Unable to connect to Deepgram.
    """

    status_code = 503
    error_code = "PROVIDER_CONNECTION_ERROR"
    default_message = "Unable to connect to the transcription service."


class ProviderAuthenticationError(ProviderError):
    """
    Deepgram API key is missing, invalid, or unauthorized.
    """

    status_code = 502
    error_code = "PROVIDER_AUTHENTICATION_ERROR"
    default_message = "Authentication with the transcription service failed."


class ProviderRateLimitError(ProviderError):
    """
    Deepgram rate limit or quota exceeded.
    """

    status_code = 429
    error_code = "PROVIDER_RATE_LIMIT"
    default_message = "Too many requests to the transcription service."


class ProviderResponseError(ProviderError):
    """
    Deepgram returned an unexpected response structure.
    """

    status_code = 502
    error_code = "PROVIDER_RESPONSE_ERROR"
    default_message = "The transcription service returned an unexpected response."


class NoSpeechDetectedError(ProviderError):
    """
    Audio was processed successfully but no speech was detected.
    """

    status_code = 422
    error_code = "NO_SPEECH_DETECTED"
    default_message = "No speech was detected in the recording."


# ============================================================
# Authentication / Authorization
# ============================================================

class UnauthorizedError(AppException):
    """
    Authentication is missing or invalid.
    """

    status_code = 401
    error_code = "UNAUTHORIZED"
    default_message = "Authentication is required"


class TokenExpiredError(UnauthorizedError):
    """
    JWT/token has expired.
    """
    status_code = 401
    error_code = "TOKEN_EXPIRED"
    default_message = "Authentication token has expired"


class AuthError(UnauthorizedError):
    """
    Generic authentication failure.

    Kept as a compatibility alias/class for existing code that
    may already raise AuthError.
    """

    error_code = "UNAUTHORIZED"
    default_message = "Authentication failed"


class ForbiddenError(AppException):
    """
    User is authenticated but does not have permission to perform
    the requested operation.
    """

    status_code = 403
    error_code = "FORBIDDEN"
    default_message = "You do not have permission to perform this action"


class VaultLockedError(AppException):
    """
    Memory vault is locked. Passphrase is required to unlock it.
    """

    status_code = 423
    error_code = "VAULT_LOCKED"
    default_message = "Memory vault is locked. Unlock the vault to access encrypted data."


class DecryptionError(AppException):
    """
    Decryption failed due to corrupted data, mismatched AAD, or invalid key.
    """

    status_code = 400
    error_code = "DECRYPTION_FAILED"
    default_message = "Decryption failed: corrupted data, mismatched AAD, or invalid key."


# ============================================================
# Rate Limiting / Quotas
# ============================================================

class RateLimitedError(AppException):
    """
    Request was rejected because the client exceeded the
    configured rate limit.
    """

    status_code = 429
    error_code = "RATE_LIMIT_EXCEEDED"
    default_message = "Rate limit exceeded. Please try again later."

    def __init__(
        self,
        message: str | None = None,
        retry_after: int | None = None,
        details: dict | None = None,
    ) -> None:

        headers = (
            {"Retry-After": str(retry_after)}
            if retry_after is not None
            else None
        )

        super().__init__(
            message=message,
            details=details,
            headers=headers,
        )


class QuotaExceededError(AppException):
    """
    User/account has exceeded an allocated quota.
    """

    status_code = 402
    error_code = "QUOTA_EXCEEDED"
    default_message = "Quota exceeded"


# ============================================================
# Generic CRUD / Resource Errors
# ============================================================

class NotFoundError(AppException):
    status_code = 404
    error_code = "NOT_FOUND"
    default_message = "Resource not found"


class ConflictError(AppException):
    status_code = 409
    error_code = "CONFLICT"
    default_message = "Resource conflict"


class ValidationError(AppException):
    status_code = 422
    error_code = "VALIDATION_ERROR"
    default_message = "Invalid request data"


class InvalidInputError(AppException):
    status_code = 400
    error_code = "INVALID_INPUT"
    default_message = "Invalid input provided"

    def __init__(
        self,
        message: str | None = None,
        field: str | None = None,
        details: dict | None = None,
    ) -> None:

        if field and not message:
            message = f"Invalid input for field: {field}"

        merged_details = {
            "field": field,
            **(details or {}),
        }

        super().__init__(
            message=message,
            status_code=400,
            error_code="INVALID_INPUT",
            details=merged_details,
        )


class RequestError(AppException):
    """
    A client request is syntactically valid but cannot be processed.
    """

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        *,
        details: dict | None = None,
    ) -> None:

        super().__init__(
            message=message,
            status_code=status_code,
            error_code=f"HTTP_{status_code}",
            details=details,
        )


class InvalidQueryError(AppException):
    status_code = 400
    error_code = "INVALID_QUERY"
    default_message = "Invalid query format or empty query"


# ============================================================
# Resource-Specific Not Found Errors
# ============================================================

class VisitorNotFoundError(NotFoundError):
    error_code = "VISITOR_NOT_FOUND"
    default_message = "Visitor not found"


class FeatureNotFoundError(NotFoundError):
    error_code = "FEATURE_NOT_FOUND"
    default_message = "Feature not found"


class EmailNotFoundError(NotFoundError):
    error_code = "EMAIL_NOT_FOUND"
    default_message = "Email not found"

class ClientNotFoundError(NotFoundError):
    error_code = "CLIENT_NOT_FOUND"
    default_message = "Client not found"


# ============================================================
# AI / RAG / Model Errors
# ============================================================

class ModelNotLoadedError(AppException):
    status_code = 503
    error_code = "MODEL_NOT_LOADED"
    default_message = "Model is not loaded or failed to initialize"


class LanguageDetectionError(AppException):
    status_code = 422
    error_code = "LANGUAGE_DETECTION_FAILED"
    default_message = "Failed to detect language from input"


class TransliterationError(AppException):
    status_code = 422
    error_code = "TRANSLITERATION_FAILED"
    default_message = "Failed to transliterate text"


class TranslationError(AppException):
    status_code = 422
    error_code = "TRANSLATION_FAILED"
    default_message = "Failed to translate text"


class EmotionClassificationError(AppException):
    status_code = 422
    error_code = "EMOTION_CLASSIFICATION_FAILED"
    default_message = "Failed to classify emotion/LLM rate limit hit"


class RetrievalFailedError(AppException):
    status_code = 502
    error_code = "RETRIEVAL_FAILED"
    default_message = (
        "Failed to retrieve relevant chunks from knowledge base"
    )


class LLMGenerationError(AppException):
    status_code = 502
    error_code = "LLM_GENERATION_FAILED"
    default_message = "LLM failed to generate response"