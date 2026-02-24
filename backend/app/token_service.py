"""Token lifecycle: obtain and refresh InvertirOnline bearer tokens."""

import asyncio
import logging
import time
from typing import Optional

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.schemas import TokenResponse, TokenState

logger = logging.getLogger(__name__)

_TOKEN_REQUEST_ATTEMPTS = 3
_TOKEN_REQUEST_BACKOFF_SECONDS = 0.8
_TOKEN_CONNECT_TIMEOUT_SECONDS = 7.0
_TOKEN_READ_TIMEOUT_SECONDS = 20.0
_TOKEN_WRITE_TIMEOUT_SECONDS = 20.0
_TOKEN_POOL_TIMEOUT_SECONDS = 7.0
_TOKEN_GENERIC_BACKOFF_SECONDS = 20.0


class TokenService:
    """
    Manages IOL access_token and refresh_token.
    Refreshes automatically when access_token is expired or within buffer.
    """

    _shared_state: Optional[TokenState] = None
    _shared_backoff_until: float = 0.0
    _shared_backoff_reason: str | None = None

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._state: Optional[TokenState] = self._copy_state(self.__class__._shared_state)
        self._last_error: str | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _copy_state(state: Optional[TokenState]) -> Optional[TokenState]:
        if state is None:
            return None
        return TokenState.model_validate(state.model_dump())

    def _is_state_valid(self, state: Optional[TokenState]) -> bool:
        if not state:
            return False
        buffer = self._settings.token_refresh_buffer_seconds
        return state.expires_at > time.time() + buffer

    @classmethod
    def _set_shared_state(cls, state: Optional[TokenState]) -> None:
        cls._shared_state = cls._copy_state(state)

    @classmethod
    def _set_shared_backoff(cls, *, seconds: float, reason: str | None = None) -> None:
        cls._shared_backoff_until = max(cls._shared_backoff_until, time.time() + max(0.0, seconds))
        cls._shared_backoff_reason = reason

    @classmethod
    def _clear_shared_backoff(cls) -> None:
        cls._shared_backoff_until = 0.0
        cls._shared_backoff_reason = None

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
        self._set_shared_state(self._state)
        self._clear_shared_backoff()
        return self._state

    def _is_valid(self) -> bool:
        return self._is_state_valid(self._state)

    async def get_token(self, force_refresh: bool = False) -> TokenState:
        """
        Return current valid token state; refresh if expired or forced.
        Raises ValueError if credentials are missing or token request fails.
        """
        if self._state and not force_refresh and self._is_valid():
            return self._state
        if not force_refresh and self._is_state_valid(self.__class__._shared_state):
            self._state = self._copy_state(self.__class__._shared_state)
            if self._state is not None:
                return self._state

        async with self._lock:
            if self._state and not force_refresh and self._is_valid():
                return self._state
            if not force_refresh and self._is_state_valid(self.__class__._shared_state):
                self._state = self._copy_state(self.__class__._shared_state)
                if self._state is not None:
                    return self._state

            if not force_refresh and time.time() < self.__class__._shared_backoff_until:
                wait_left = int(self.__class__._shared_backoff_until - time.time()) + 1
                reason = self.__class__._shared_backoff_reason or "rate limit"
                raise ValueError(f"IOL auth temporarily backoff ({reason}). Retry in ~{wait_left}s.")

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
        timeout = httpx.Timeout(
            connect=_TOKEN_CONNECT_TIMEOUT_SECONDS,
            read=_TOKEN_READ_TIMEOUT_SECONDS,
            write=_TOKEN_WRITE_TIMEOUT_SECONDS,
            pool=_TOKEN_POOL_TIMEOUT_SECONDS,
        )
        self._last_error = None

        for attempt in range(1, _TOKEN_REQUEST_ATTEMPTS + 1):
            try:
                async with httpx.AsyncClient() as client:
                    resp = await client.post(
                        self._settings.token_url,
                        data=data,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        timeout=timeout,
                    )
            except httpx.HTTPError as exc:
                self._last_error = f"{exc.__class__.__name__}: {exc}"
                if attempt < _TOKEN_REQUEST_ATTEMPTS:
                    await asyncio.sleep(_TOKEN_REQUEST_BACKOFF_SECONDS * attempt)
                    continue
                self._set_shared_backoff(
                    seconds=_TOKEN_GENERIC_BACKOFF_SECONDS,
                    reason=f"{exc.__class__.__name__}",
                )
                return None

            if resp.status_code != 200:
                self._last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                if resp.status_code == 429:
                    retry_after_raw = resp.headers.get("Retry-After")
                    retry_after = 60.0
                    if retry_after_raw:
                        try:
                            retry_after = float(retry_after_raw)
                        except (TypeError, ValueError):
                            retry_after = 60.0
                    self._set_shared_backoff(
                        seconds=retry_after,
                        reason=f"HTTP 429; Retry-After={retry_after_raw or 'n/a'}",
                    )
                if resp.status_code >= 500 and attempt < _TOKEN_REQUEST_ATTEMPTS:
                    await asyncio.sleep(_TOKEN_REQUEST_BACKOFF_SECONDS * attempt)
                    continue
                if resp.status_code >= 500:
                    self._set_shared_backoff(
                        seconds=_TOKEN_GENERIC_BACKOFF_SECONDS,
                        reason=f"HTTP {resp.status_code}",
                    )
                return None

            try:
                body = resp.json()
                parsed = TokenResponse(
                    access_token=body["access_token"],
                    refresh_token=body["refresh_token"],
                    expires_in=int(body.get("expires_in", 1200)),
                    token_type=body.get("token_type", "bearer"),
                )
            except (KeyError, ValidationError) as exc:
                self._last_error = f"Invalid token payload: {exc}"
                return None

            expires_at = time.time() + parsed.expires_in
            self._state = TokenState(
                access_token=parsed.access_token,
                refresh_token=parsed.refresh_token,
                expires_in=parsed.expires_in,
                expires_at=expires_at,
            )
            self._set_shared_state(self._state)
            self._clear_shared_backoff()
            self._last_error = None
            return self._state

        return None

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
            if self._last_error:
                logger.warning("IOL login failed: %s", self._last_error)
            raise ValueError(
                "IOL login failed. Check IOL_USERNAME and IOL_PASSWORD and API availability. "
                f"Last error: {self._last_error or 'unknown'}"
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
