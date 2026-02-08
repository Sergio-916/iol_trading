"""Token lifecycle: obtain and refresh InvertirOnline bearer tokens."""

import time
from typing import Optional

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.schemas import TokenResponse, TokenState


class TokenService:
    """
    Manages IOL access_token and refresh_token.
    Refreshes automatically when access_token is expired or within buffer.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._state: Optional[TokenState] = None

    def set_tokens(
        self,
        access_token: str,
        refresh_token: str,
        expires_in: int = 1200,
    ) -> TokenState:
        """Set token state directly (e.g. after external login)."""
        self._state = TokenState(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
            expires_at=time.time() + expires_in,
        )
        return self._state

    def _is_valid(self) -> bool:
        if not self._state:
            return False
        buffer = self._settings.token_refresh_buffer_seconds
        return self._state.expires_at > time.time() + buffer

    async def get_token(self, force_refresh: bool = False) -> TokenState:
        """
        Return current valid token state; refresh if expired or forced.
        Raises ValueError if credentials are missing or token request fails.
        """
        if self._state and not force_refresh and self._is_valid():
            return self._state

        # Try refresh_token first
        if self._state and self._state.refresh_token:
            new_state = await self._refresh(self._state.refresh_token)
            if new_state:
                return new_state

        # Fall back to username/password
        if not self._settings.has_credentials():
            raise ValueError(
                "IOL credentials not set. Set IOL_USERNAME and IOL_PASSWORD in .env or environment."
            )
        return await self._login()

    async def _request_token(self, data: dict[str, str]) -> Optional[TokenState]:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                self._settings.token_url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=30.0,
            )
        if resp.status_code != 200:
            return None
        try:
            body = resp.json()
            parsed = TokenResponse(
                access_token=body["access_token"],
                refresh_token=body["refresh_token"],
                expires_in=int(body.get("expires_in", 1200)),
                token_type=body.get("token_type", "bearer"),
            )
        except (KeyError, ValidationError):
            return None
        expires_at = time.time() + parsed.expires_in
        self._state = TokenState(
            access_token=parsed.access_token,
            refresh_token=parsed.refresh_token,
            expires_in=parsed.expires_in,
            expires_at=expires_at,
        )
        return self._state

    async def _refresh(self, refresh_token: str) -> Optional[TokenState]:
        return await self._request_token(
            {
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        )

    async def _login(self) -> TokenState:
        state = await self._request_token(
            {
                "username": self._settings.iol_username,
                "password": self._settings.iol_password,
                "grant_type": "password",
            }
        )
        if state is None:
            raise ValueError(
                "IOL login failed. Check IOL_USERNAME and IOL_PASSWORD and API availability."
            )
        return state

    def get_auth_headers_sync(self) -> dict[str, str]:
        """
        Synchronous helper that returns headers with current token.
        For use in sync code; prefer get_token() + Authorization header in async code.
        """
        if not self._state or not self._is_valid():
            raise RuntimeError("Token not available or expired; call get_token() first.")
        return {
            "Authorization": f"Bearer {self._state.access_token}",
            "Content-Type": "application/json",
        }
