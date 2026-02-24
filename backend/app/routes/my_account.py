"""My account endpoints: portfolio + cached available funds."""

import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from app.db import get_connection
from app.deps import get_iol_client
from app.iol_client import IOLClient, IOLClientError
from app.schemas import AvailableFundsResponse, PortafolioResponse
from app.trade_journal.available_funds import (
    load_latest_available_funds_snapshot,
    refresh_available_funds_snapshot,
)

router = APIRouter(tags=["my_account"])


@router.get("/portfolio", response_model=PortafolioResponse)
async def get_portfolio(
    iol_client: IOLClient = Depends(get_iol_client),
) -> PortafolioResponse:
    """
    GET portfolio (holdings) from IOL API.
    Returns country, activos (assets) with titulo, pricing, and parking info.
    """
    try:
        return await iol_client.get_portafolio()
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        ) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL API error: {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )


@router.get("/account/available-funds", response_model=AvailableFundsResponse)
async def get_available_funds(
    conn=Depends(get_connection),
    iol_client: IOLClient = Depends(get_iol_client),
) -> AvailableFundsResponse:
    """
    Return cached available funds from trade journal.
    If cache is empty, bootstrap once from broker and persist snapshot.
    """
    cached = await load_latest_available_funds_snapshot(conn)
    if cached is not None:
        return cached

    try:
        return await refresh_available_funds_snapshot(
            conn,
            iol_client,
            source="account/available-funds/bootstrap",
        )
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        ) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL API error: {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )


@router.post(
    "/account/available-funds/sync",
    response_model=AvailableFundsResponse,
    status_code=status.HTTP_200_OK,
)
async def sync_available_funds(
    conn=Depends(get_connection),
    iol_client: IOLClient = Depends(get_iol_client),
) -> AvailableFundsResponse:
    """
    Force refresh available funds from broker and update trade journal cache.
    """
    try:
        return await refresh_available_funds_snapshot(
            conn,
            iol_client,
            source="account/available-funds/sync",
        )
    except IOLClientError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        ) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"IOL API error: {e.response.status_code}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        )
