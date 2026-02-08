"""Health check endpoints: service health and IOL API health."""

from fastapi import APIRouter, Depends

from app.config import Settings
from app.deps import get_iol_client, get_settings, get_token_service
from app.iol_client import IOLClient
from app.schemas import AppHealthResponse, HealthCheckResponse
from app.token_service import TokenService

router = APIRouter(tags=["health"])


@router.get("/health", response_model=AppHealthResponse)
async def health(
    settings: Settings = Depends(get_settings),
    token_service: TokenService = Depends(get_token_service),
) -> AppHealthResponse:
    """
    Service health: checks that the app is up and we have valid IOL token.
    Does not call IOL API; use GET /api/health/iol for that.
    """
    token_valid = False
    if settings.has_credentials():
        try:
            await token_service.get_token()
            token_valid = True
        except Exception:
            pass
    app_status = "ok" if token_valid else "degraded"
    return AppHealthResponse(
        status=app_status,
        service="iol-trading",
        token_valid=token_valid,
        iol_api_status=None,
        iol_api_message=None,
    )


@router.get("/health/iol", response_model=AppHealthResponse)
async def health_iol(
    token_service: TokenService = Depends(get_token_service),
    iol_client: IOLClient = Depends(get_iol_client),
) -> AppHealthResponse:
    """
    Full health: ensures token is valid and calls IOL HealthCheck API.
    Returns combined status and IOL API response details.
    """
    token_valid = False
    iol_status: str | None = None
    iol_message: str | None = None
    try:
        await token_service.get_token()
        token_valid = True
    except Exception as e:
        return AppHealthResponse(
            status="error",
            service="iol-trading",
            token_valid=False,
            iol_api_status=None,
            iol_api_message=str(e),
        )
    try:
        iol_health: HealthCheckResponse = await iol_client.health_check()
        iol_status = iol_health.status
        iol_message = iol_health.message
    except Exception as e:
        iol_status = "error"
        iol_message = str(e)
    overall = "ok" if token_valid and (iol_status == "ok" or iol_status == "OK") else "degraded"
    if not token_valid:
        overall = "error"
    return AppHealthResponse(
        status=overall,
        service="iol-trading",
        token_valid=token_valid,
        iol_api_status=iol_status,
        iol_api_message=iol_message,
    )
