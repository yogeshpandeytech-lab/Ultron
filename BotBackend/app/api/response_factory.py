"""
Centralized response factory for the application.

Provides:
    - Standard JSON success responses
    - Standard JSON error responses
    - Browser-facing HTML success pages
    - Browser-facing HTML error pages

JSON responses are used by normal API/frontend requests.

HTML responses are used by browser-facing action links such as
email verification, unsubscribe links, confirmation links, etc.
"""

from html import escape
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from app.config import settings
from app.schemas.api_response import ApiResponse


class ResponseHandler:
    # ============================================================
    # JSON RESPONSES
    # ============================================================

    @staticmethod
    def success(
        data: Any = None,
        message: str = "Success",
        status_code: int = 200,
    ) -> JSONResponse:
        """
        Create a standard successful JSON API response.

        Example:
            return ResponseHandler.success(
                data=user,
                message="User created successfully",
                status_code=201,
            )
        """

        return JSONResponse(
            status_code=status_code,
            content=jsonable_encoder(
                ApiResponse[Any](
                    success=True,
                    message=message,
                    status_code=status_code,
                    data=data,
                )
            ),
        )


    @staticmethod
    def error(
        message: str = "Something went wrong",
        status_code: int = 500,
        error_code: str = "INTERNAL_ERROR",
        errors: Any = None,
    ) -> JSONResponse:
        """
        Create a standard failed JSON API response.

        Args:
            message:
                Human-readable error message.

            status_code:
                HTTP status code.

            error_code:
                Stable machine-readable error identifier.

            errors:
                Optional additional structured error information.

        Example:
            return ResponseHandler.error(
                message="User not found",
                status_code=404,
                error_code="USER_NOT_FOUND",
            )

        Example with additional details:
            return ResponseHandler.error(
                message="Invalid input",
                status_code=422,
                error_code="INVALID_INPUT",
                errors={"field": "email"},
            )
        """

        return JSONResponse(
            status_code=status_code,
            content=jsonable_encoder(
                ApiResponse[Any](
                    success=False,
                    message=message,
                    status_code=status_code,
                    error_code=error_code,
                    errors=errors,
                )
            ),
        )



    # ============================================================
    # HTML RESPONSES
    # ============================================================

    @staticmethod
    def html_success(
        message: str,
        status_code: int = 200,
    ) -> HTMLResponse:
        """
        Create a browser-facing HTML success page.

        Used for routes that are opened directly in a browser,
        such as email action/confirmation links.
        """

        return ResponseHandler._html_page(
            icon="✓",
            color="#16a34a",
            message=message,
            status_code=status_code,
        )

    @staticmethod
    def html_error(
        message: str,
        status_code: int = 400,
    ) -> HTMLResponse:
        """
        Create a browser-facing HTML error page.

        Used for routes that are opened directly in a browser
        and need to display an error message.
        """

        return ResponseHandler._html_page(
            icon="✕",
            color="#dc2626",
            message=message,
            status_code=status_code,
        )

    @staticmethod
    def _html_page(
        *,
        icon: str,
        color: str,
        message: str,
        status_code: int,
    ) -> HTMLResponse:
        """
        Internal helper for generating HTML pages.

        The message is escaped before being inserted into HTML
        to prevent HTML injection.
        """

        safe_message = escape(message)

        return HTMLResponse(
            content=f"""
            <!DOCTYPE html>
            <html lang="en">
              <head>
                <meta charset="UTF-8">
                <meta
                    name="viewport"
                    content="width=device-width, initial-scale=1.0"
                >
                <title>{escape(settings.ASSISTANT_NAME)} Chatbot</title>
              </head>

              <body style="
                font-family: -apple-system, BlinkMacSystemFont,
                             'Segoe UI', sans-serif;
                text-align: center;
                padding: 80px 20px;
                background: #f8fafc;
                margin: 0;
              ">

                <div style="
                  max-width: 600px;
                  margin: 0 auto;
                ">

                  <div style="
                    font-size: 56px;
                    line-height: 1;
                    color: {color};
                  ">
                    {icon}
                  </div>

                  <h2 style="
                    color: #1e293b;
                    margin-top: 20px;
                    font-size: 24px;
                    font-weight: 600;
                  ">
                    {safe_message}
                  </h2>

                  <p style="
                    color: #64748b;
                    margin-top: 12px;
                    font-size: 15px;
                  ">
                    You can close this tab now.
                  </p>

                </div>

              </body>
            </html>
            """,
            status_code=status_code,
        )