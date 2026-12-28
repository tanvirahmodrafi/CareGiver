import hmac

from fastapi import Header, HTTPException, Query, status

from app.core.config import get_settings


def require_api_key(x_api_key: str | None = Header(None), api_key: str | None = Query(None, include_in_schema=False)):
    """API key via `X-API-Key` header (query param accepted only so <img>/<iframe> previews work)."""
    key = x_api_key or api_key
    if not key or not hmac.compare_digest(key.encode(), get_settings().api_key.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")
    return key
