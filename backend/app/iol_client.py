"""InvertirOnline API client: authenticated requests and HealthCheck."""

from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.schemas import HealthCheckResponse, PortafolioResponse, SerieHistoricaItem
from app.token_service import TokenService


# Default path for IOL HealthCheck (from API docs)
IOL_HEALTH_PATH = "/api/HealthCheck"
IOL_PORTAFOLIO_PATH = "/api/portafolio"
IOL_ESTADO_CUENTA_PATH = "/api/estadocuenta"
IOL_OPERACIONES_PATHS = ("/api/operaciones", "/api/v2/operaciones")
IOL_BUY_PATHS = ("/api/operar/Comprar", "/api/v2/operar/Comprar")
IOL_SELL_PATHS = ("/api/operar/Vender", "/api/v2/operar/Vender")


class IOLClientError(Exception):
    """Raised when IOL API request fails (auth or HTTP)."""


class IOLClient:
    """Async client for InvertirOnline API with automatic token handling."""

    def __init__(self, settings: Settings, token_service: TokenService) -> None:
        self._settings = settings
        self._token_service = token_service

    async def _headers(self) -> dict[str, str]:
        token_state = await self._token_service.get_token()
        return {
            "Authorization": f"Bearer {token_state.access_token}",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        retry_on_401: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        url = path if path.startswith("http") else f"{self._settings.api_base_url}{path}"
        headers = await self._headers()
        kwargs.setdefault("headers", {}).update(headers)
        async with httpx.AsyncClient() as client:
            resp = await client.request(method, url, timeout=30.0, **kwargs)
        if resp.status_code == 401 and retry_on_401:
            await self._token_service.get_token(force_refresh=True)
            headers = await self._headers()
            kwargs["headers"].update(headers)
            async with httpx.AsyncClient() as client:
                resp = await client.request(method, url, timeout=30.0, **kwargs)
        return resp

    async def health_check(self, path: str = IOL_HEALTH_PATH) -> HealthCheckResponse:
        """
        Call IOL HealthCheck endpoint.
        Returns parsed HealthCheckResponse; on HTTP error or parse error,
        returns a response with status/message indicating failure.
        """
        try:
            resp = await self._request("GET", path)
            if resp.status_code != 200:
                return HealthCheckResponse(
                    status="error",
                    message=f"HTTP {resp.status_code}: {resp.text[:200]}",
                )
            data = resp.json()
            # IOL may return different shapes; try common fields
            status = data.get("status", data.get("Status", "ok"))
            message = data.get("message", data.get("Message"))
            return HealthCheckResponse(status=str(status), message=message)
        except ValidationError as e:
            return HealthCheckResponse(status="error", message=str(e))
        except httpx.HTTPError as e:
            return HealthCheckResponse(status="error", message=str(e))
        except Exception as e:
            return HealthCheckResponse(status="error", message=str(e))

    async def get_portafolio(self, path: str = IOL_PORTAFOLIO_PATH) -> PortafolioResponse:
        """
        GET /api/portafolio - portfolio (holdings) for the account.
        Returns parsed PortafolioResponse; on HTTP error raises or returns empty structure.
        """
        resp = await self._request("GET", path)
        resp.raise_for_status()
        data = resp.json()
        return PortafolioResponse.model_validate(data)

    async def get_estado_cuenta(self, path: str = IOL_ESTADO_CUENTA_PATH) -> dict[str, Any]:
        """
        GET /api/estadocuenta - account balances and available funds.
        Returns raw dict from IOL.
        """
        resp = await self._request("GET", path)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def get_operacion(self, operation_number: int) -> dict[str, Any]:
        """
        GET operation details by broker operation number.
        Tries known operations endpoints for compatibility.
        """
        if operation_number <= 0:
            raise ValueError("operation_number must be > 0")

        last_status_error: httpx.HTTPStatusError | None = None
        for base_path in IOL_OPERACIONES_PATHS:
            path = f"{base_path}/{operation_number}"
            resp = await self._request("GET", path)
            if resp.status_code in (404, 405):
                continue
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                last_status_error = exc
                break

            data = resp.json()
            return data if isinstance(data, dict) else {"data": data}

        if last_status_error is not None:
            raise last_status_error
        raise IOLClientError("Unable to read operation details: all operations endpoints failed")

    async def cancel_operacion(self, operation_number: int) -> dict[str, Any]:
        """
        Cancel pending operation by broker operation number.
        Tries known operations endpoints for compatibility.
        """
        if operation_number <= 0:
            raise ValueError("operation_number must be > 0")

        last_status_error: httpx.HTTPStatusError | None = None
        for base_path in IOL_OPERACIONES_PATHS:
            path = f"{base_path}/{operation_number}"
            resp = await self._request("DELETE", path)
            if resp.status_code in (404, 405):
                continue
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                last_status_error = exc
                break

            try:
                data = resp.json()
                return data if isinstance(data, dict) else {"data": data}
            except ValueError:
                return {"raw": resp.text, "status_code": resp.status_code}

        if last_status_error is not None:
            raise last_status_error
        raise IOLClientError("Unable to cancel operation: all operations endpoints failed")

    async def get_serie_historica(
        self,
        mercado: str,
        simbolo: str,
        fecha_desde: str,
        fecha_hasta: str,
        ajustada: str = "ajustada",
    ) -> list[SerieHistoricaItem]:
        """
        GET /api/{mercado}/Titulos/{simbolo}/Cotizacion/seriehistorica/{fechaDesde}/{fechaHasta}/{ajustada}
        Returns list of OHLC-like bars.
        """
        path = (
            f"/api/{mercado}/Titulos/{simbolo}/Cotizacion/seriehistorica"
            f"/{fecha_desde}/{fecha_hasta}/{ajustada}"
        )
        resp = await self._request("GET", path)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []
        return [SerieHistoricaItem.model_validate(item) for item in data]

    async def buy_stock(
        self,
        *,
        market: str,
        symbol: str,
        quantity: int,
        price: float,
        plazo: str = "t0",
        validez: str | None = None,
        tipo_orden: str = "precioLimite",
        monto: float = 0,
        id_fuente: int = 0,
    ) -> dict[str, Any]:
        """
        Submit buy order to IOL API.
        Tries known buy endpoints for compatibility.
        """
        return await self._submit_order(
            paths=IOL_BUY_PATHS,
            market=market,
            symbol=symbol,
            quantity=quantity,
            price=price,
            plazo=plazo,
            validez=validez,
            tipo_orden=tipo_orden,
            monto=monto,
            id_fuente=id_fuente,
        )

    async def sell_stock(
        self,
        *,
        market: str,
        symbol: str,
        quantity: int,
        price: float,
        plazo: str = "t0",
        validez: str | None = None,
        tipo_orden: str = "precioLimite",
        monto: float = 0,
        id_fuente: int = 0,
    ) -> dict[str, Any]:
        """
        Submit sell order to IOL API.
        Tries known sell endpoints for compatibility.
        """
        return await self._submit_order(
            paths=IOL_SELL_PATHS,
            market=market,
            symbol=symbol,
            quantity=quantity,
            price=price,
            plazo=plazo,
            validez=validez,
            tipo_orden=tipo_orden,
            monto=monto,
            id_fuente=id_fuente,
        )

    async def _submit_order(
        self,
        *,
        paths: tuple[str, ...],
        market: str,
        symbol: str,
        quantity: int,
        price: float,
        plazo: str,
        validez: str | None,
        tipo_orden: str,
        monto: float,
        id_fuente: int,
    ) -> dict[str, Any]:
        """Submit operar/Comprar or operar/Vender payload to IOL."""
        if not validez:
            validez = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = {
            "mercado": market,
            "simbolo": symbol,
            "cantidad": quantity,
            "precio": price,
            "plazo": plazo,
            "validez": validez,
            "tipoOrden": tipo_orden,
            "monto": monto,
            "idFuente": id_fuente,
        }

        last_status_error: httpx.HTTPStatusError | None = None
        for idx, path in enumerate(paths):
            resp = await self._request("POST", path, json=payload)
            if resp.status_code in (404, 405) and idx < len(paths) - 1:
                continue
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                last_status_error = exc
                break

            try:
                data = resp.json()
                return data if isinstance(data, dict) else {"data": data}
            except ValueError:
                return {"raw": resp.text, "status_code": resp.status_code}

        if last_status_error is not None:
            raise last_status_error
        raise IOLClientError("Unable to submit order: all operar endpoints failed")
