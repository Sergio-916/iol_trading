"""Shared FastAPI dependencies (settings, token service, IOL client)."""

from pathlib import Path

from fastapi import Request

from app.config import Settings, load_settings
from app.iol_client import IOLClient
from app.token_service import TokenService

_BACKEND_ROOT = Path(__file__).resolve().parent.parent


def get_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = load_settings(project_root=_BACKEND_ROOT)
        request.app.state.settings = settings
    return settings


def get_token_service(request: Request) -> TokenService:
    token_service = getattr(request.app.state, "token_service", None)
    if token_service is None:
        settings = get_settings(request)
        token_service = TokenService(settings)
        request.app.state.token_service = token_service
    return token_service


def get_iol_client(request: Request) -> IOLClient:
    iol_client = getattr(request.app.state, "iol_client", None)
    if iol_client is None:
        settings = get_settings(request)
        token_service = get_token_service(request)
        iol_client = IOLClient(settings, token_service)
        request.app.state.iol_client = iol_client
    return iol_client
