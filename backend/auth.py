"""Αυθεντικοποίηση API αιτημάτων μέσω του X-API-Key header."""

import secrets
from fastapi import Header, HTTPException, status
from backend.config import settings


async def verify_api_key(x_api_key: str = Header(default="", alias="X-API-Key")) -> str:
    """Επαληθεύει σε σταθερό χρόνο (timing-safe) το X-API-Key header."""
    expected = settings.api_key
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Μη έγκυρο ή απόν X-API-Key.",
        )
    return x_api_key
