from app.core.origin_validation import validate_websocket_handshake
from datetime import date
import json
import logging

from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.api.deps import ChatServiceDep, DbDep, AdminDep, rate_limit
from app.config import settings
from app.core.ratelimit import check_rate_limit, enforce_rate_limits, get_client_ip
from app.schemas.chat import ChatHistoryResponse, ChatWebSocketEvent, SendMessageRequest, TurnResponse
from app.api.response_factory import ResponseHandler
from app.schemas.api_response import ApiResponse
from app.core.sanitizer import mask_secrets
from app.core.middleware.jwt_handler import (
    ROLE_MAP,
    _decode_token,
    get_user_id_from_bearer,
)
from app.core.exceptions import (
    AppException,
    ForbiddenError,
    RateLimitedError,
    TokenExpiredError,
    UnauthorizedError,
)
from app.core.security import NAME_CLAIM, ROLE_CLAIM
from app.communication.websocket_manager import websocket_manager
from app.repository.sql.user_repo import UserRepository




router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)


@router.post(
    "/messages",
    response_model=ApiResponse[TurnResponse],
    dependencies=[Depends(rate_limit("chat:message", user_id_in_payload=True))],
)
async def send_message(
    payload: SendMessageRequest,
    chat_service: ChatServiceDep,
    db: DbDep,
    request: Request,
):
    token_user_id = get_user_id_from_bearer(request)
    if not token_user_id and str(payload.user_id).strip().isdigit():
        # Numeric ids are real accounts; without a token anyone could chat as the owner.
        raise UnauthorizedError("Not authenticated")
    effective_user_id = token_user_id or payload.user_id
    if effective_user_id and str(effective_user_id).isdigit():
        user_repo = UserRepository(db)
        user_obj = await user_repo.get_by_id(int(effective_user_id))
        role = getattr(user_obj, "role", getattr(user_obj, "role_id", None))
        if user_obj and role != 4:
            has_chat = await user_repo.has_feature(int(effective_user_id), "nexus.chat")
            if not has_chat:
                raise ForbiddenError("NEXUS chat feature is not enabled for this user")

    clean_query, _ = mask_secrets(payload.query)
    payload.query = clean_query
    result = await chat_service.handle_message(
        user_id=effective_user_id or payload.user_id,
        query=payload.query,
        conversation_id=payload.conversation_id,
        db=db,
    )
    return ResponseHandler.success(message="Message sent successfully", status_code=200, data=result)



@router.websocket("/ws/messages")
async def send_message_websocket(
    websocket: WebSocket,
    chat_service: ChatServiceDep,
    db: DbDep,
) -> None:
    if not await validate_websocket_handshake(websocket):
        return

    # ============================================================
    # 1. GET CLIENT IP
    # ============================================================

    client_ip = get_client_ip(websocket)

    # ============================================================
    # 2. GLOBAL IP RATE LIMIT
    #
    # HTTP middleware WebSocket ko cover nahi karta,
    # isliye yahan explicitly check karna zaroori hai.
    # ============================================================

    try:
        global_key = f"ratelimit:global:{client_ip}"

        await check_rate_limit(
            key=global_key,
            limit=settings.GLOBAL_RATE_LIMIT,
            window_seconds=settings.GLOBAL_RATE_WINDOW_SECONDS,
            context={
                "ip": client_ip,
                "path": websocket.url.path,
                "method": "WEBSOCKET",
            },
        )

    except RateLimitedError:
        logger.warning(
            "WebSocket connection blocked by global rate limit",
            extra={
                "ip": client_ip,
                "path": websocket.url.path,
            },
        )

        await websocket.close(
            code=1008,
            reason="Rate limit exceeded",
        )
        return

    # ============================================================
    # 3. GET ACCESS TOKEN FROM QUERY PARAMETER
    #
    # ws://host/ws/messages?access_token=JWT
    # ============================================================

    access_token = websocket.query_params.get("access_token")

    if not access_token:
        await websocket.close(
            code=1008,
            reason="Authentication required",
        )
        return

    # ============================================================
    # 4. VALIDATE JWT USING EXISTING JWT HANDLER
    #
    # Existing JWT handler is NOT modified.
    # ============================================================

    try:
        token_payload = _decode_token(access_token)

    except TokenExpiredError:
        await websocket.close(
            code=1008,
            reason="Token expired",
        )
        return

    except UnauthorizedError:
        await websocket.close(
            code=1008,
            reason="Invalid token",
        )
        return

    # ============================================================
    # 5. EXTRACT USER + ROLE
    #    Same logic as existing get_current_user()
    # ============================================================

    role_raw = token_payload.get(
        ROLE_CLAIM,
        token_payload.get("role"),
    )

    role = ROLE_MAP.get(
        role_raw,
        role_raw,
    )

    authenticated_user_id = token_payload.get("UserId")

    if (
        role not in {"user", "admin"}
        or authenticated_user_id is None
    ):
        await websocket.close(
            code=1008,
            reason="Invalid token claims",
        )
        return

    authenticated_user_id = str(authenticated_user_id)

    if role != "admin":
        user_repo = UserRepository(db)
        has_chat = await user_repo.has_feature(int(authenticated_user_id), "nexus.chat")
        if not has_chat:
            logger.warning(f"User {authenticated_user_id} denied chat websocket (missing nexus.chat)")
            await websocket.close(
                code=1008,
                reason="Feature nexus.chat is not enabled for this user",
            )
            return

    # ============================================================
    # 6. ACCEPT ONLY AFTER AUTHENTICATION + RATE LIMIT
    # ============================================================

    connection = await websocket_manager.connect(
        websocket,
        user_id=authenticated_user_id,
        channel="chat",
    )

    logger.info(
        "Authenticated WebSocket connected",
        extra={
            "user_id": authenticated_user_id,
            "role": role,
            "ip": client_ip,
        },
    )

    # ============================================================
    # 7. EVENT HELPERS
    # ============================================================

    async def send_event(event: ChatWebSocketEvent) -> None:
        await websocket_manager.send_json(connection, event.model_dump(mode="json"))

    async def send_status(
        step: str,
        message: str,
    ) -> None:
        await send_event(
            ChatWebSocketEvent(
                type="status",
                success=True,
                status="processing",
                step=step,
                message=message,
            )
        )

    # ============================================================
    # 8. MESSAGE LOOP
    # ============================================================

    try:
        while True:

            # ----------------------------------------------------
            # Receive message
            # ----------------------------------------------------

            try:
                raw_payload = await websocket.receive_json()

                payload = SendMessageRequest.model_validate(
                    raw_payload
                )

            except json.JSONDecodeError:
                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="validation",
                        message="Please send a valid JSON object.",
                        error_code="INVALID_JSON",
                    )
                )
                continue

            except ValidationError as exc:

                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="validation",
                        message="Please send a valid chat message.",
                        error_code="VALIDATION_ERROR",
                        errors={
                            "details": exc.errors()
                        },
                    )
                )

                continue

            # ----------------------------------------------------
            # IMPORTANT:
            # Client ka user_id JWT wale user_id se match hona chahiye.
            # ----------------------------------------------------

            if str(payload.user_id) != authenticated_user_id:

                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="authorization",
                        message="User identity does not match the authenticated user.",
                        error_code="USER_ID_MISMATCH",
                    )
                )

                continue

            # ----------------------------------------------------
            # Per-message rate limit
            # ----------------------------------------------------

            try:

                rule = settings.RATE_LIMITS.get(
                    "chat:message",
                    settings.RATE_LIMIT_DEFAULT,
                )

                await enforce_rate_limits(
                    rule_name="chat:message",
                    rule=rule,
                    user_id=authenticated_user_id,
                    client_ip=client_ip,
                )

                # ------------------------------------------------
                # Accepted
                # ------------------------------------------------

                await send_status(
                    "accepted",
                    "Message received. I am getting started.",
                )

                # ------------------------------------------------
                # Chat service
                # ------------------------------------------------

                clean_query, _ = mask_secrets(payload.query)
                payload.query = clean_query
                result = await chat_service.handle_message(
                    user_id=authenticated_user_id,
                    query=payload.query,
                    conversation_id=payload.conversation_id,
                    db=db,
                    status_callback=send_status,
                    image_base64=payload.image_base64,
                )

                # ------------------------------------------------
                # Final result
                # ------------------------------------------------

                await send_event(
                    ChatWebSocketEvent(
                        type="result",
                        success=True,
                        status="completed",
                        step="complete",
                        message="Here is what I found.",
                        data=result,
                    )
                )

            except RateLimitedError as exc:

                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="rate_limit",
                        message=str(exc),
                        error_code="RATE_LIMITED",
                    )
                )

            except AppException as exc:

                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="failed",
                        message=exc.message,
                        error_code=exc.error_code,
                        errors=exc.details,
                    )
                )

            except WebSocketDisconnect:
                raise  # the user closed the page mid-answer: nothing failed, and nobody is left to tell

            except Exception:

                logger.exception(
                    "WebSocket chat turn failed"
                )

                await send_event(
                    ChatWebSocketEvent(
                        type="error",
                        success=False,
                        status="failed",
                        step="failed",
                        message=(
                            "I could not complete that request. "
                            "Please try again."
                        ),
                        error_code="INTERNAL_ERROR",
                    )
                )

    except WebSocketDisconnect:

        logger.info(
            "Chat WebSocket disconnected",
            extra={
                "user_id": authenticated_user_id,
                "ip": client_ip,
            },
        )
    finally:
        websocket_manager.disconnect(connection)

@router.get(
    "/getUserChatByDateRange",
    response_model=ApiResponse[ChatHistoryResponse],
    dependencies=[Depends(rate_limit("chat:read"))],
)
async def get_user_chat_by_date_range(
    chat_service: ChatServiceDep,
    _admin: AdminDep,
    user_id: int = Query(...),
    from_date: date = Query(..., description="Start date, e.g. 2026-08-15"),
    to_date: date = Query(..., description="End date (inclusive), e.g. 2026-08-20"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, le=200, ge=1),
):
    offset = (page - 1) * page_size
    messages, total = await chat_service.get_chat_by_user_and_date_range(
        user_id=user_id,
        from_date=from_date,
        to_date=to_date,
        limit=page_size,
        offset=offset,
    )
    response = ChatHistoryResponse(
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
        items=messages,
    )
    return ResponseHandler.success(
        message="User chat history fetched successfully", status_code=200, data=response
    )


@router.get(
    "/history",
    response_model=ApiResponse[ChatHistoryResponse],
    dependencies=[Depends(rate_limit("chat:read"))],
)
async def get_user_chat_history_endpoint(
    chat_service: ChatServiceDep,
    db: DbDep,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, le=100, ge=1),
    user_id: int | None = Query(default=None),
    email: str | None = Query(default=None),
):
    token_user_id = get_user_id_from_bearer(request)
    target_user_id: int | None = None
    if token_user_id and str(token_user_id).isdigit():
        target_user_id = int(token_user_id)
    elif user_id is not None or email:
        # Chat history is private: the id or email alone does not prove who is asking.
        raise UnauthorizedError("Not authenticated")

    if not target_user_id:
        return ResponseHandler.success(
            message="No user identifier provided",
            status_code=200,
            data=ChatHistoryResponse(
                total=0,
                page=page,
                page_size=page_size,
                total_pages=0,
                items=[],
            ),
        )

    offset = (page - 1) * page_size
    items, total = await chat_service.get_user_chat_history(
        user_id=target_user_id,
        limit=page_size,
        offset=offset,
    )
    response = ChatHistoryResponse(
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size if page_size > 0 else 0,
        items=items,
    )
    return ResponseHandler.success(
        message="Chat history fetched successfully", status_code=200, data=response
    )

