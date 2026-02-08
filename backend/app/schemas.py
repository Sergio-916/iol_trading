"""Pydantic models for API requests and responses."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TokenResponse(BaseModel):
    """Response from IOL /token endpoint (password or refresh_token grant)."""

    access_token: str = Field(..., description="Bearer token for API calls")
    refresh_token: str = Field(..., description="Token to obtain new access_token")
    expires_in: int = Field(default=900, description="Access token TTL in seconds")
    token_type: str = Field(default="bearer", description="Token type")


class TokenState(BaseModel):
    """In-memory token state including computed expiry time."""

    access_token: str
    refresh_token: str
    expires_in: int
    expires_at: float = Field(..., description="Unix timestamp when access_token expires")


class HealthCheckResponse(BaseModel):
    """Response from IOL HealthCheck API (structure may vary; extend as needed)."""

    status: str = Field(default="ok", description="Health status from IOL")
    message: str | None = Field(default=None, description="Optional message from API")


class AppHealthResponse(BaseModel):
    """Our service health: app up + optional IOL API status."""

    status: str = Field(..., description="ok | degraded | error")
    service: str = Field(default="iol-trading", description="Service name")
    token_valid: bool = Field(..., description="Whether we have a valid IOL token")
    iol_api_status: str | None = Field(default=None, description="IOL HealthCheck result if requested")
    iol_api_message: str | None = Field(default=None, description="IOL message or error detail")


class AvailableFundsItemResponse(BaseModel):
    account_number: str
    account_type: str
    currency: str
    state: str | None = None
    available: float
    available_to_operate: float
    total: float


class AvailableFundsResponse(BaseModel):
    total_in_pesos: float
    items: list[AvailableFundsItemResponse] = Field(default_factory=list)


# --- Portafolio (IOL GET /api/portafolio) ---


class PortafolioTitulo(BaseModel):
    """Instrument details inside a portfolio asset."""

    simbolo: str = ""
    descripcion: str = ""
    pais: str = ""
    mercado: str = ""
    tipo: str = ""
    plazo: str = ""
    moneda: str = ""


class PortafolioParking(BaseModel):
    """Parking info for an asset (optional)."""

    disponibleInmediato: float = 0


class PortafolioActivo(BaseModel):
    """Single asset in the portfolio."""

    cantidad: float = 0
    comprometido: float = 0
    puntosVariacion: float = 0
    variacionDiaria: float = 0
    ultimoPrecio: float = 0
    ppc: float = 0
    gananciaPorcentaje: float = 0
    gananciaDinero: float = 0
    valorizado: float = 0
    titulo: PortafolioTitulo = Field(default_factory=PortafolioTitulo)
    parking: PortafolioParking | None = None


class PortafolioResponse(BaseModel):
    """Response from IOL GET /api/portafolio."""

    pais: str | int = Field(default=0, description="Country code or name")
    activos: list[PortafolioActivo] = Field(default_factory=list)


# --- Serie historica (IOL GET .../Cotizacion/seriehistorica/...) ---


class SerieHistoricaPuntas(BaseModel):
    """Bid/ask puntas in a historica item."""

    cantidadCompra: float = 0
    precioCompra: float = 0
    precioVenta: float = 0
    cantidadVenta: float = 0


class SerieHistoricaItem(BaseModel):
    """Single OHLC-like bar in serie historica response. IOL may return null for some fields."""

    ultimoPrecio: float = 0
    variacion: float = 0
    apertura: float = 0
    maximo: float = 0
    minimo: float = 0
    fechaHora: str = ""
    tendencia: str = ""
    cierreAnterior: float = 0
    montoOperado: float = 0
    volumenNominal: float = 0
    precioPromedio: float = 0
    moneda: str = ""
    precioAjuste: float = 0
    interesesAbiertos: float = 0
    puntas: list[SerieHistoricaPuntas] | None = None
    cantidadOperaciones: int = 0
    descripcionTitulo: str | None = None
    plazo: str | None = None
    laminaMinima: float = 0
    lote: float = 0


# --- Portfolio positions (DB snapshot) ---


class PortfolioPositionResponse(BaseModel):
    symbol: str
    market: str
    plazo: str
    currency: str
    country: str | None = None
    description: str | None = None
    asset_type: str | None = None
    quantity: float
    committed: float
    last_price: float
    ppc: float
    daily_change: float
    points_variation: float
    gain_percent: float
    gain_money: float
    valuation: float
    available_immediate: float | None = None
    updated_at: datetime

    @classmethod
    def from_row(cls, row) -> "PortfolioPositionResponse":
        return cls(
            symbol=row.symbol,
            market=row.market,
            plazo=row.plazo,
            currency=row.currency,
            country=row.country,
            description=row.description,
            asset_type=row.asset_type,
            quantity=row.quantity,
            committed=row.committed,
            last_price=row.last_price,
            ppc=row.ppc,
            daily_change=row.daily_change,
            points_variation=row.points_variation,
            gain_percent=row.gain_percent,
            gain_money=row.gain_money,
            valuation=row.valuation,
            available_immediate=row.available_immediate,
            updated_at=row.updated_at,
        )


class PortfolioPositionsResponse(BaseModel):
    count: int
    positions: list[PortfolioPositionResponse] = Field(default_factory=list)


class PortfolioSyncResponse(BaseModel):
    upserted: int
    removed: int


# --- Qualified stocks signals ---


class QualifiedStockSignalResponse(BaseModel):
    symbol: str
    market: str
    timeframe: str
    currency: str
    signal: Literal["buy", "sell", "none"]
    has_buy_signal: bool
    has_sell_signal: bool
    signal_date: str | None = None
    last_close: float | None = None
    stats: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime


class QualifiedStockSignalsListResponse(BaseModel):
    count: int
    processed: int
    skipped_empty: int
    items: list[QualifiedStockSignalResponse] = Field(default_factory=list)


class QualifiedStockSignalsSyncResponse(BaseModel):
    count: int
    processed: int
    skipped_empty: int
    upserted: int
    removed: int


class OrderRiskDefaultsResponse(BaseModel):
    risk_per_trade: float = Field(default=0.0, ge=0)
    sl_atr_mult: float = Field(default=0.0, ge=0)
    tp_rr: float = Field(default=0.0, ge=0)


class StockBuyRequest(BaseModel):
    mercado: str = "bCBA"
    simbolo: str
    cantidad: int = Field(..., ge=1)
    precio: float = Field(..., gt=0)
    plazo: str = "t0"
    validez: str | None = None
    tipoOrden: str = "precioLimite"
    monto: float = 0
    idFuente: int = 0
    currency: str = "ARS"
    timeframe: str | None = None
    stop_loss_enabled: bool = False
    take_profit_enabled: bool = False
    stop_loss_price: float | None = Field(default=None, gt=0)
    take_profit_price: float | None = Field(default=None, gt=0)


class StockBuyResponse(BaseModel):
    ok: bool = True
    symbol: str
    market: str
    plazo: str
    currency: str
    quantity: int
    price: float
    stream_id: str
    stream_version: int
    portfolio_upserted: int
    portfolio_removed: int
    qualified_upserted: int
    qualified_removed: int
    order_result: dict[str, Any] = Field(default_factory=dict)


class StockSellRequest(StockBuyRequest):
    pass


class StockSellResponse(StockBuyResponse):
    pass


# --- Trade journal (event sourcing) ---
# Re-exported for backward compatibility with existing imports.
from app.trade_journal.schemas import (
    TradeEventAppendRequest,
    TradeEventAppendResponse,
    TradeEventListResponse,
    TradeEventResponse,
)
