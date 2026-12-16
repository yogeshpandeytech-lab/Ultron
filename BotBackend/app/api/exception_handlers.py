"""
The application's single global exception-to-HTTP-response registry.

All application exceptions inherit from AppException and are converted
into the standard API response format through ResponseHandler.
"""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.response_factory import ResponseHandler
from app.core.exceptions import AppException


logger = logging.getLogger(__name__)


def register_exception_handlers(app: FastAPI) -> None:
    """
    Register all global exception handlers once during application
    construction.
    """

    # ============================================================
    # Application Exceptions
    # ============================================================

    @app.exception_handler(AppException)
    async def handle_app_exception(
        request: Request,
        exc: AppException,
    ):
        logger.warning(
            "Handled application error",
            extra={
                "error_code": exc.error_code,
                "path": request.url.path,
            },
        )

        response = ResponseHandler.error(
            message=exc.message,
            status_code=exc.status_code,
            error_code=exc.error_code,
            errors=exc.details,
        )

        if exc.headers:
            response.headers.update(exc.headers)

        return response

    # ============================================================
    # FastAPI / Starlette HTTP Exceptions
    # ============================================================

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ):
        return ResponseHandler.error(
            message=str(exc.detail) if exc.detail else "Request failed",
            status_code=exc.status_code,
            error_code=f"HTTP_{exc.status_code}",
        )

    # ============================================================
    # Request Validation Errors
    # ============================================================

  # ============================================================
    # Request Validation Errors
    # ============================================================

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ):
        logger.warning(
            "Request validation failed",
            extra={
                "path": request.url.path,
            },
        )

        # --- FIX: Extracting only JSON-safe fields from Pydantic errors ---
        safe_errors = []
        for err in exc.errors():
            safe_errors.append({
                "loc": err.get("loc"),
                "msg": err.get("msg"),  # Sirf error message (string) le rahe hain
                "type": err.get("type")
            })
        # ------------------------------------------------------------------

        return ResponseHandler.error(
            message="Request data is invalid, check the field names and types.",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code="VALIDATION_ERROR",
            errors={
                "details": safe_errors,  # Ab yahan raw errors ki jagah safe_errors bhejein
            },
        )
    # ============================================================
    # Unexpected / Unhandled Exceptions
    # ============================================================

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(
        request: Request,
        exc: Exception,
    ):
        logger.error(
            "Unhandled exception",
            extra={
                "path": str(request.url),
            },
            exc_info=True,
        )

        return ResponseHandler.error(
            message="Something went wrong. Please try again or contact support.",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code="INTERNAL_ERROR",
        )