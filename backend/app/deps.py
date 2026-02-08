"""Shared FastAPI dependencies (settings, token service, IOL client)."""

from pathlib import Path

from fastapi import Depends

from app.config import Settings, load_settings
from app.iol_client import IOLClient
from app.token_service import TokenService

_BACKEND_ROOT = Path(__file__).resolve().parent.parent


def get_settings() -> Settings:
    return load_settings(project_root=_BACKEND_ROOT)


def get_token_service(settings: Settings = Depends(get_settings)) -> TokenService:
    return TokenService(settings)


def get_iol_client(
    settings: Settings = Depends(get_settings),
    token_service: TokenService = Depends(get_token_service),
) -> IOLClient:
    return IOLClient(settings, token_service)
