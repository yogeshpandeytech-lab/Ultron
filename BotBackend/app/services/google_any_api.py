"""Any Google service, not only the ones with their own tool in google_tools.py.

Google publishes a machine-readable list of all its APIs ("Discovery"). With it the task loop can:
1. `exec_find_google_api` - find the API and the method for a job ("YouTube channel stats",
   "make a Google Form"), with its address, parameters and the permission (scope) it needs;
2. `exec_google_read` - call a GET address with the owner's Google sign-in (no approval needed);
3. `exec_google_change` - call POST/PUT/PATCH/DELETE (registered as needing the owner's approval).

Two things only the owner can do, and the tools say so plainly when they are missing:
- turn the API on in their Google Cloud project (google_tools turns Google's 403 into that advice);
- give a new permission: the tool remembers the scope it needs (google_account.ask_for_scopes) and
  Settings > Google account then shows "Connect Google" again to approve it.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.services import google_account
from app.services.google_tools import _tool, _call

DIRECTORY_URL = "https://www.googleapis.com/discovery/v1/apis?preferred=true"
CACHE_SECONDS = 24 * 3600
MAX_METHODS = 25
_cache: dict[str, tuple[float, Any]] = {}


async def _cached_json(url: str) -> Any:
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    async with httpx.AsyncClient(timeout=20.0) as client:  # Discovery is public: no sign-in sent
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()
    _cache[url] = (time.time(), data)
    return data


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def _score(words: set[str], *texts: str) -> int:
    hay = " ".join(texts).lower()
    return sum(1 for w in words if w in hay)


def _all_methods(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Every method of a Discovery document, nested resources included, with its full address."""
    base = f"{doc.get('rootUrl', '')}{doc.get('servicePath', '')}"
    found, stack = [], [doc]
    while stack:
        node = stack.pop()
        for method in (node.get("methods") or {}).values():
            params = {
                name: {k: p.get(k) for k in ("location", "required", "type", "description") if p.get(k) is not None}
                for name, p in (method.get("parameters") or {}).items()
            }
            for p in params.values():
                if "description" in p:
                    p["description"] = str(p["description"])[:120]
            found.append({
                "id": method.get("id", ""),
                "http_method": method.get("httpMethod", "GET"),
                "url": base + (method.get("flatPath") or method.get("path") or ""),
                "description": str(method.get("description") or "")[:200],
                "parameters": params,
                "scopes": method.get("scopes", []),
            })
        stack.extend((node.get("resources") or {}).values())
    return found


@_tool
async def exec_find_google_api(params: dict[str, Any]) -> dict[str, Any]:
    """Which Google API and method does this job? Give `query` ("youtube channel videos"), and `api`
    (e.g. "youtube") once known to list that API's matching methods."""
    words = _words(str(params.get("query") or ""))
    directory = (await _cached_json(DIRECTORY_URL)).get("items", [])
    api_name = str(params.get("api") or "").strip().lower()
    if not api_name:
        ranked = sorted(directory, key=lambda a: _score(words, a["name"], a.get("title", ""), a.get("description", "")), reverse=True)
        return {"apis": [
            {"api": a["name"], "version": a["version"], "title": a.get("title", ""), "description": a.get("description", "")[:160]}
            for a in ranked[:6] if _score(words, a["name"], a.get("title", ""), a.get("description", ""))
        ], "next": "Call again with api=<name> to see its methods."}
    entry = next((a for a in directory if a["name"] == api_name), None)
    if not entry:
        raise ValueError(f"Google has no API named '{api_name}'. Search without 'api' first.")
    methods = _all_methods(await _cached_json(entry["discoveryRestUrl"]))
    methods.sort(key=lambda m: _score(words, m["id"], m["description"]), reverse=True)
    return {
        "api": api_name,
        "title": entry.get("title", ""),
        "turn_on": f"Google Cloud Console > APIs & Services > Library > \"{entry.get('title', api_name)}\" > Enable",
        "methods": methods[:MAX_METHODS],
        "how": "Fill {placeholders} in url from parameters with location 'path'; others go in 'query'. "
               "Use connector.google.read for GET, connector.google.change for the rest, and pass the method's scopes.",
    }


def _check_address(url: str) -> str:
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme != "https" or not (host == "googleapis.com" or host.endswith(".googleapis.com")):
        raise ValueError("Only Google API addresses (https://….googleapis.com/…) can be called with the Google sign-in.")
    if "{" in url:
        raise ValueError("Fill the {placeholders} in the address first.")
    return url


def _narrowest(scopes: list[str], method: str) -> str:
    """The least powerful permission that works: a read-only one for reading."""
    if not scopes:
        return ""
    readonly = [s for s in scopes if "readonly" in s]
    return (readonly[0] if method == "GET" and readonly else sorted(scopes, key=len)[0])


async def _run(method: str, params: dict[str, Any]) -> dict[str, Any]:
    url = _check_address(str(params.get("url") or ""))
    try:
        result = await _call(method, url, params=params.get("query") or None,
                             json=params.get("body") if method != "GET" else None)
    except google_account.GoogleNotConnected as exc:
        scope = _narrowest(list(params.get("scopes") or []), method)
        if "permission" in str(exc).lower() and scope:
            google_account.ask_for_scopes([scope])
            raise google_account.GoogleNotConnected(
                "Google needs one more permission for this. Ask the owner to open Settings > Google account "
                "and press Connect Google to approve it, then try again."
            ) from exc
        raise
    text = result if isinstance(result, str) else None
    return {"result": text[:6000] if text is not None else result}


@_tool
async def exec_google_read(params: dict[str, Any]) -> dict[str, Any]:
    """GET any Google API address with the owner's sign-in."""
    return await _run("GET", params)


@_tool
async def exec_google_change(params: dict[str, Any]) -> dict[str, Any]:
    """POST/PUT/PATCH/DELETE any Google API address (the task loop asks the owner first)."""
    method = str(params.get("method") or "POST").upper()
    if method not in {"POST", "PUT", "PATCH", "DELETE"}:
        raise ValueError("method must be POST, PUT, PATCH or DELETE (use connector.google.read to read).")
    return await _run(method, params)
