"""Deezer's public REST API (api.deezer.com), for what the Pipe API never returns.

No login is involved: these endpoints are public. They are the only source of
album genres, UPC, record type and track BPM. Calls are throttled under Deezer's
published quota (50 requests per 5 seconds) and successful answers are cached
for the life of the process, since this metadata practically never changes.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .config import timeout_seconds
from .errors import ToolError

logger = logging.getLogger("mcp_deezer.public_api")

BASE_URL = "https://api.deezer.com"
CONCURRENCY = 5
MIN_INTERVAL = 0.11  # ~9 requests/s overall, under the 10/s quota
CACHE_MAX = 5000

_session: Any = None
_loop: Any = None
_semaphore: asyncio.Semaphore
_pace_lock: asyncio.Lock
_last_request = 0.0
_cache: dict[str, dict[str, Any]] = {}


def _bind_loop() -> None:
    """asyncio primitives belong to one event loop: rebuild them if the loop changed."""
    global _loop, _semaphore, _pace_lock
    loop = asyncio.get_running_loop()
    if loop is not _loop:
        _loop = loop
        _semaphore = asyncio.Semaphore(CONCURRENCY)
        _pace_lock = asyncio.Lock()


def _get_session() -> Any:
    global _session
    if _session is None:
        import aiohttp

        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_seconds()))
    return _session


async def close() -> None:
    global _session
    session, _session = _session, None
    if session is not None:
        await session.close()


async def _pace() -> None:
    global _last_request
    async with _pace_lock:
        loop = asyncio.get_running_loop()
        wait = _last_request + MIN_INTERVAL - loop.time()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_request = loop.time()


async def fetch(path: str) -> dict[str, Any]:
    """GET ``/path`` and return the JSON object; ToolError on a Deezer error."""
    if path in _cache:
        return _cache[path]
    _bind_loop()
    async with _semaphore:
        for attempt in range(3):
            await _pace()
            async with _get_session().get(f"{BASE_URL}/{path}") as response:
                if response.status == 429 or response.status >= 500:
                    await asyncio.sleep(1 + attempt)
                    continue
                data = await response.json(content_type=None)
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict):
                # code 4 = quota exceeded: wait and retry; anything else is final
                if error.get("code") == 4 and attempt < 2:
                    await asyncio.sleep(2)
                    continue
                raise ToolError(f"Deezer public API: {error.get('message') or 'error'} ({path}).")
            if not isinstance(data, dict):
                raise ToolError(f"Deezer public API returned no object for {path}.")
            if len(_cache) >= CACHE_MAX:
                _cache.pop(next(iter(_cache)))
            _cache[path] = data
            return data
    raise ToolError(f"Deezer public API is rate limiting or unavailable ({path}).")


def album_extras(data: dict[str, Any]) -> dict[str, Any]:
    """Genres, UPC and record type from a public ``/album/{id}`` answer."""
    genres = (data.get("genres") or {}).get("data") or []
    names = [g.get("name") for g in genres if isinstance(g, dict) and g.get("name")]
    extras: dict[str, Any] = {}
    genre_id = data.get("genre_id")
    if isinstance(genre_id, int) and genre_id > 0:
        extras["genre_id"] = genre_id
    if names:
        extras["genres"] = names
    for key, target in (("upc", "upc"), ("record_type", "record_type")):
        if data.get(key):
            extras[target] = data[key]
    return extras


def track_extras(data: dict[str, Any]) -> dict[str, Any]:
    """BPM from a public ``/track/{id}`` answer; Deezer sends 0 when it does not know."""
    bpm = data.get("bpm")
    return {"bpm": bpm} if isinstance(bpm, int | float) and bpm > 0 else {}


async def album_extras_for(album_id: str) -> dict[str, Any]:
    """Best effort: a failure here must not break a Pipe answer that already worked."""
    try:
        return album_extras(await fetch(f"album/{album_id}"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("public album %s lookup failed: %s", album_id, exc)
        return {}


async def track_extras_for(track_id: str) -> dict[str, Any]:
    try:
        return track_extras(await fetch(f"track/{track_id}"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("public track %s lookup failed: %s", track_id, exc)
        return {}
