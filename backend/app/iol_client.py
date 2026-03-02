"""InvertirOnline API client: authenticated requests and HealthCheck."""

from datetime import datetime, timedelta, timezone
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
IOL_COTIZACION_PATHS = (
    "/api/{mercado}/Titulos/{simbolo}/Cotizacion",
    "/api/v2/{mercado}/Titulos/{simbolo}/Cotizacion",
)
IOL_SERIE_AJUSTADA_PATHS = ("ajustada", "sinAjustar")
IOL_COTIZACION_INSTRUMENTOS_PATH = "/api/v2/{pais}/Titulos/Cotizacion/Instrumentos"
IOL_COTIZACIONES_TODOS_PATH = "/api/v2/Cotizaciones/{instrumento}/{pais}/Todos"
IOL_COTIZACIONES_PANEL_PATH = "/api/v2/Cotizaciones/{instrumento}/{panel}/{pais}"

class IOLClientError(Exception):
    """Raised when IOL API request fails (auth or HTTP)."""


class IOLClient:
    """Async client for InvertirOnline API with automatic token handling."""

    def __init__(self, settings: Settings, token_service: TokenService) -> None:
        self._settings = settings
        self._token_service = token_service

    async def _headers(self) -> dict[str, str]:
        try:
            token_state = await self._token_service.get_token()
        except ValueError as exc:
            raise IOLClientError(f"IOL auth unavailable: {exc}") from exc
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
            try:
                await self._token_service.get_token(force_refresh=True)
            except ValueError as exc:
                raise IOLClientError(f"IOL auth refresh failed: {exc}") from exc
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

    async def get_cotizacion_instrumentos(self, *, pais: str) -> list[str]:
        """
        GET /api/v2/{pais}/Titulos/Cotizacion/Instrumentos
        Return unique list of instrumentos for the country.
        """
        country = (pais or "").strip()
        if not country:
            return []

        path = IOL_COTIZACION_INSTRUMENTOS_PATH.format(pais=country)
        resp = await self._request("GET", path)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return []

        items: list[str] = []
        for row in payload:
            if not isinstance(row, dict):
                continue
            value = row.get("instrumento")
            if isinstance(value, str):
                item = value.strip()
                if item and item not in items:
                    items.append(item)
        return items

    async def get_cotizaciones_todos(self, *, instrumento: str, pais: str) -> list[dict[str, Any]]:
        """
        GET /api/v2/Cotizaciones/{Instrumento}/{Pais}/Todos
        Return normalized list of titulo rows.
        """
        instrument = (instrumento or "").strip()
        country = (pais or "").strip()
        if not instrument or not country:
            return []

        path = IOL_COTIZACIONES_TODOS_PATH.format(instrumento=instrument, pais=country)
        resp = await self._request("GET", path)
        resp.raise_for_status()
        payload = resp.json()

        if isinstance(payload, dict):
            items = payload.get("titulos")
            if not isinstance(items, list):
                return []
            return [item for item in items if isinstance(item, dict)]

        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []

    async def get_user_stocks_titulos(
        self,
        *,
        pais: str = "Argentina",
        instrumento: str = "Acciones",
        symbols: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch user stocks (titulos) from IOL Cotizaciones /Todos.
        Resolves instrumento from API if needed; optionally filters by symbols.
        Descriptions (descripcionTitulo) should be filled from DB by the caller.
        """
        if not instrumento.strip():
            instruments = await self.get_cotizacion_instrumentos(pais=pais)
            if instruments:
                instrumento = instruments[0].strip()
            else:
                return []
        titulos_raw = await self.get_cotizaciones_todos(
            instrumento=instrumento,
            pais=pais,
        )
        if not symbols:
            return titulos_raw
        symbols_upper = {s.strip().upper() for s in symbols if s}
        return [
            item
            for item in titulos_raw
            if isinstance(item, dict)
            and str(item.get("simbolo") or "").strip().upper() in symbols_upper
        ]

    async def get_cotizaciones_panel(
        self,
        *,
        instrumento: str,
        panel: str,
        pais: str,
    ) -> list[dict[str, Any]]:
        """
        GET /api/v2/Cotizaciones/{Instrumento}/{Panel}/{Pais}
        Return normalized list of titulo rows for one panel.
        """
        instrument = (instrumento or "").strip()
        panel_name = (panel or "").strip()
        country = (pais or "").strip()
        if not instrument or not panel_name or not country:
            return []

        path = IOL_COTIZACIONES_PANEL_PATH.format(
            instrumento=instrument,
            panel=panel_name,
            pais=country,
        )
        resp = await self._request("GET", path)
        resp.raise_for_status()
        payload = resp.json()

        if isinstance(payload, dict):
            items = payload.get("titulos")
            if not isinstance(items, list):
                return []
            return [item for item in items if isinstance(item, dict)]

        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []

    async def get_ticker_description(
        self,
        *,
        market: str,
        symbol: str,
        lookback_days: int = 45,
    ) -> str | None:
        """
        Resolve full ticker description from IOL API.

        Strategy:
        1) Try quote endpoints (.../Cotizacion).
        2) Fallback to seriehistorica and read descripcionTitulo.
        """
        market_norm = (market or "").strip()
        symbol_norm = (symbol or "").strip()
        if not market_norm or not symbol_norm:
            return None

        for template in IOL_COTIZACION_PATHS:
            path = template.format(mercado=market_norm, simbolo=symbol_norm)
            try:
                resp = await self._request("GET", path)
            except httpx.HTTPError:
                continue
            if resp.status_code in (404, 405):
                continue
            if resp.status_code >= 400:
                continue
            try:
                payload = resp.json()
            except ValueError:
                continue
            description = _extract_description_from_payload(payload)
            if description:
                return description

        now = datetime.now(timezone.utc)
        start = now - timedelta(days=max(lookback_days, 1))
        try:
            items = await self.get_serie_historica(
                mercado=market_norm,
                simbolo=symbol_norm,
                fecha_desde=start.strftime("%Y-%m-%d"),
                fecha_hasta=now.strftime("%Y-%m-%d"),
                ajustada="ajustada",
            )
        except Exception:
            return None

        for item in reversed(items):
            value = (item.descripcionTitulo or "").strip()
            if value:
                return value
        return None

    async def get_ticker_last_price(
        self,
        *,
        market: str,
        symbol: str,
        lookback_days: int = 7,
    ) -> float | None:
        """
        Resolve current last price for a ticker.

        Strategy:
        1) Try quote endpoints (.../Cotizacion).
        2) Fallback to latest seriehistorica ultimoPrecio.
        """
        market_norm = (market or "").strip()
        symbol_norm = (symbol or "").strip()
        if not market_norm or not symbol_norm:
            return None

        for template in IOL_COTIZACION_PATHS:
            path = template.format(mercado=market_norm, simbolo=symbol_norm)
            try:
                resp = await self._request("GET", path)
            except httpx.HTTPError:
                continue
            if resp.status_code in (404, 405):
                continue
            if resp.status_code >= 400:
                continue
            try:
                payload = resp.json()
            except ValueError:
                continue
            price = _extract_last_price_from_payload(payload)
            if price is not None and price > 0:
                return price

        now = datetime.now(timezone.utc)
        start = now - timedelta(days=max(lookback_days, 1))
        for ajustada in IOL_SERIE_AJUSTADA_PATHS:
            try:
                items = await self.get_serie_historica(
                    mercado=market_norm,
                    simbolo=symbol_norm,
                    fecha_desde=start.strftime("%Y-%m-%d"),
                    fecha_hasta=now.strftime("%Y-%m-%d"),
                    ajustada=ajustada,
                )
            except Exception:
                continue
            for item in reversed(items):
                price = float(item.ultimoPrecio or 0)
                if price > 0:
                    return price
        return None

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


def _extract_description_from_payload(payload: Any) -> str | None:
    """Extract instrument description from various IOL payload shapes."""
    if isinstance(payload, dict):
        for key in ("descripcionTitulo", "descripcion", "description", "nombre"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        nested = payload.get("titulo")
        if isinstance(nested, dict):
            for key in ("descripcion", "description", "nombre"):
                value = nested.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return None

    if isinstance(payload, list):
        for item in payload:
            value = _extract_description_from_payload(item)
            if value:
                return value
    return None


def _extract_last_price_from_payload(payload: Any) -> float | None:
    """Extract last price from typical IOL quote payload fields."""
    if isinstance(payload, dict):
        for key in (
            "ultimoPrecio",
            "ultimo",
            "precioUltimo",
            "lastPrice",
            "last",
            "precio",
            "cierre",
        ):
            value = _coerce_positive_float(payload.get(key))
            if value is not None:
                return value
        nested = payload.get("titulo")
        if isinstance(nested, dict):
            value = _extract_last_price_from_payload(nested)
            if value is not None:
                return value
        return None

    if isinstance(payload, list):
        for item in payload:
            value = _extract_last_price_from_payload(item)
            if value is not None:
                return value
    return None


def _coerce_positive_float(value: Any) -> float | None:
    """Convert unknown value to positive float."""
    if isinstance(value, (int, float)):
        num = float(value)
        return num if num > 0 else None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if "," in raw and "." in raw:
            if raw.rfind(",") > raw.rfind("."):
                raw = raw.replace(".", "").replace(",", ".")
            else:
                raw = raw.replace(",", "")
        else:
            raw = raw.replace(",", ".")
        try:
            num = float(raw)
        except ValueError:
            return None
        return num if num > 0 else None
    return None
