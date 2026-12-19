"""Security and multi-tenant authentication dependencies for FastAPI."""

import hmac
import logging
import os
import re

from fastapi import Header, HTTPException, Security, status
from fastapi.security import APIKeyHeader

from src.storage.factory import get_storage_engine
from src.utils.athlete import get_active_athlete_id

log = logging.getLogger(__name__)

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
_USER_ID_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,128}$")


def get_current_user(
    x_api_key: str | None = Security(API_KEY_HEADER),
    x_user_id: str | None = Header(default=None, alias="X-User-ID"),
) -> str:
    """Validates the API Key and resolves the authorized tenant user_id.

    Behavior:
    1. Rejects invalid user_id characters to prevent injection/traversal.
    2. If AUTH_DISABLED is 'true', falls back to x_user_id or DEFAULT_USER_ID.
    3. Otherwise, validates x_api_key via constant-time compare or StorageEngine.
    """
    auth_disabled = os.getenv("AUTH_DISABLED", "false").lower() in ("true", "1", "yes")
    default_user = get_active_athlete_id()

    effective_user_id = (x_user_id or default_user).strip()
    if not _USER_ID_RE.fullmatch(effective_user_id) or ".." in effective_user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid 'X-User-ID' format. Use 1-128 alphanumeric, '_', '.', '@', or '-' characters.",
        )

    if auth_disabled:
        return effective_user_id

    # Constant-time comparison against master API key when configured
    master_key = os.getenv("BIOMETRIC_API_KEY")
    if master_key and x_api_key is not None and hmac.compare_digest(x_api_key, master_key):
        return effective_user_id

    if not x_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing required 'X-API-Key' header.",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    engine = get_storage_engine()
    is_valid = engine.validate_api_key(x_api_key, effective_user_id)
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Invalid API Key for user '{effective_user_id}'.",
        )

    return effective_user_id
