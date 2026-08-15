"""PMEX contract-aware instrument models for proxy-backed Batch 1 foundations."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import Field

from models.common import PlatformModel
from models.market import AssetClass


class PMEXInstrumentType(StrEnum):
    PROXY = "proxy"
    CONTRACT = "contract"


class PMEXMetadataCoverage(StrEnum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    PROXY_ONLY = "PROXY_ONLY"


class PMEXInstrument(PlatformModel):
    canonical_symbol: str = Field(min_length=1)
    symbol_id: str = Field(min_length=1)
    market_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    underlying_commodity: str = Field(min_length=1)
    category: str = Field(min_length=1)
    provider_symbol: str = Field(min_length=1)
    instrument_type: PMEXInstrumentType = PMEXInstrumentType.PROXY
    contract_specific: bool = False
    provider_market: str = Field(min_length=1)
    target_market: str = Field(min_length=1)
    contract_month: str | None = None
    expiry_date: date | None = None
    is_active: bool = True
    lot_size: float | None = Field(default=None, gt=0)
    tick_size: float | None = Field(default=None, gt=0)
    currency_unit: str | None = None
    provider: str = Field(min_length=1)
    metadata_coverage: PMEXMetadataCoverage = PMEXMetadataCoverage.PROXY_ONLY
    metadata_status: str = Field(min_length=1)
    asset_class: AssetClass = AssetClass.FUTURES
