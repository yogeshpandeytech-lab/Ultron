"""Connect the owner's Google account (Settings > Google account). Logic: services/google_account.py."""

from __future__ import annotations

import html
import json

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.api.deps import AdminDep
from app.services import google_account

router = APIRouter(prefix="/google", tags=["Google account"])

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


def _only_this_laptop(request: Request) -> None:
    if (request.client.host if request.client else "") not in _LOOPBACK:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Google setup works only on this laptop.")


def _callback_url(request: Request) -> str:
    return f"{str(request.base_url).rstrip('/')}/api/v1/google/callback"


class GoogleClientIn(BaseModel):
    client_id: str = ""
    client_secret: str = ""
    client_json: str = ""  # or the whole file Google lets you download for the client


@router.get("/status")
async def google_status(_admin: AdminDep) -> dict:
    return google_account.status()


@router.post("/client")
async def save_google_client(payload: GoogleClientIn, request: Request, _admin: AdminDep) -> dict:
    _only_this_laptop(request)
    try:
        google_account.save_client(payload.client_id, payload.client_secret, payload.client_json)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**google_account.status(), "redirect_uri": _callback_url(request)}


@router.post("/sign-in")
async def start_google_sign_in(request: Request, _admin: AdminDep) -> dict:
    _only_this_laptop(request)
    try:
        return {"auth_url": google_account.start_sign_in(_callback_url(request))}
    except google_account.GoogleNotConnected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/callback", response_class=HTMLResponse)
async def google_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> HTMLResponse:
    """Google sends the owner here after sign-in. No ULTRON login on this page: the one-time
    `state` from start_google_sign_in is the check, and only this laptop can open it."""
    _only_this_laptop(request)
    if error or not code or not state:
        return _page("Google was not connected", html.escape(error or "The sign-in was cancelled."), ok=False)
    try:
        result = await google_account.finish_sign_in(code, state)
    except Exception as exc:  # shown to the owner on the page; the token itself is never shown
        return _page("Google was not connected", html.escape(str(exc) or type(exc).__name__), ok=False)
    return _page("Google connected", f"ULTRON can now use {html.escape(result['email'] or 'your account')}. You can close this tab.", ok=True)


@router.post("/sign-out")
async def google_sign_out(request: Request, _admin: AdminDep) -> dict:
    _only_this_laptop(request)
    await google_account.sign_out()
    return google_account.status()


def _page(title: str, text: str, *, ok: bool) -> HTMLResponse:
    color = "#38bdf8" if ok else "#f87171"
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;background:#0b1120;color:#e2e8f0;padding:36px;text-align:center'>"
        f"<h2 style='color:{color}'>{title}</h2><p>{text}</p>"
        f"<script>if(window.opener){{window.opener.postMessage({{type:'ultron-google-connected',ok:{str(ok).lower()}}},'*');}}</script>"
        "</body></html>",
        status_code=200 if ok else 400,
    )
