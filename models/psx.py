"""PSX-specific market metadata contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from models.common import PlatformModel
from models.market import AssetClass, Symbol


class PSXInstrument(PlatformModel):
    """Normalized representation of a PSX-listed security."""

    symbol: str = Field(min_length=1, description="Canonical PSX ticker without provider suffix")
    symbol_id: str = Field(min_length=1, description="Internal symbol identifier, e.g. PSX:MEBL")
    provider_symbol: str = Field(min_length=1, description="Provider-specific symbol, e.g. MEBL.KA")
    market_id: str = Field(min_length=1, default="equity:psx")
    exchange: Literal["PSX"] = "PSX"
    company_name: str | None = None
    security_type: str = Field(default="equity", min_length=1)
    sector: str | None = None
    currency: Literal["PKR"] = "PKR"
    is_active: bool = True
    market_identifier: str | None = None

    def as_symbol(self) -> Symbol:
        """Project PSX metadata into the shared Symbol contract."""
        return Symbol(
            symbol_id=self.symbol_id,
            market_id=self.market_id,
            display_name=self.company_name or self.symbol,
            asset_class=AssetClass.EQUITY,
            base_asset=self.symbol,
            quote_asset=self.currency,
            is_active=self.is_active,
        )
