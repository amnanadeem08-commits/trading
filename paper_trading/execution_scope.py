"""Fail-closed paper execution scope for M3 P4 safety phase.

Only Binance Spot paper execution is authorized. Venue authorization comes from
the canonical market identifier contract in ``models.market``, not from the
generic ``is_crypto_market`` classification helper.

Generic ``"crypto"`` is rejected for new opens. Legacy records marked
``"crypto"`` can still be loaded and their existing long positions can be closed.

Read-only scanner and calendar integrations for other markets (PSX, PMEX) stay
available. They must not reach execution.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar

from core.signal_universe import (
    normalize_crypto_symbol,
    normalize_pmex_instrument,
    normalize_psx_symbol,
)
from models.market import (
    CANONICAL_MARKET_CRYPTO_BINANCE,
    CANONICAL_MARKET_PMEX,
    CANONICAL_MARKET_PSX,
    normalize_market_id,
)
from paper_trading.exceptions import PaperExecutionScopeError

EXECUTION_SCOPE_MARKET: str = CANONICAL_MARKET_CRYPTO_BINANCE
ALLOWED_EXECUTION_MARKETS: frozenset[str] = frozenset({EXECUTION_SCOPE_MARKET})

_T = TypeVar("_T")


def resolve_execution_market(
    market_id: str | None,
    *,
    allow_generic_crypto: bool = False,
) -> str | None:
    """Return the canonical authorized execution market, or None when rejected.

    ``allow_generic_crypto`` exists only for legacy close paths. New opens must
    pass an explicit Binance Spot identity (``crypto:binance``, ``binance_spot``,
    or ``binance``).
    """
    if not isinstance(market_id, str):
        return None
    clean = market_id.strip().lower()
    if clean == "crypto" and not allow_generic_crypto:
        return None
    try:
        canonical = normalize_market_id(clean, fail_closed=True)
    except ValueError:
        return None
    if canonical not in ALLOWED_EXECUTION_MARKETS:
        return None
    return canonical


def is_execution_market_allowed(
    market_id: str | None,
    *,
    allow_generic_crypto: bool = False,
) -> bool:
    """Return True only when market_id resolves to an authorized Binance Spot market."""
    return resolve_execution_market(
        market_id,
        allow_generic_crypto=allow_generic_crypto,
    ) is not None


def authorize_execution_market(
    market_id: str | None,
    *,
    allow_generic_crypto: bool = False,
) -> str:
    """Return the canonical market or raise PaperExecutionScopeError (fail closed)."""
    canonical = resolve_execution_market(
        market_id,
        allow_generic_crypto=allow_generic_crypto,
    )
    if canonical is None:
        clean = market_id.strip() if isinstance(market_id, str) else ""
        raise PaperExecutionScopeError(
            f"Paper execution is restricted to Binance Spot ({EXECUTION_SCOPE_MARKET}); "
            f"rejected market '{clean}'. Read-only scanner and calendar integrations are unchanged.",
            market_id=clean,
            allowed=(EXECUTION_SCOPE_MARKET,),
        )
    return canonical


def canonical_position_key(market_id: str | None, symbol: str | None) -> tuple[str, str]:
    """Return a canonical ``(venue, symbol)`` key for position identity.

    Supports legacy ``"crypto"`` venue rows during read/close comparison.
    Raises ``ValueError`` when the venue or symbol has no reliable canonical form.
    """
    if not isinstance(market_id, str) or not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("market and symbol are required for canonical position identity")
    try:
        canonical_market = normalize_market_id(market_id.strip().lower(), fail_closed=True)
    except ValueError as exc:
        raise ValueError(f"unsupported position market: {market_id!r}") from exc

    try:
        if canonical_market == CANONICAL_MARKET_CRYPTO_BINANCE:
            canonical_symbol = normalize_crypto_symbol(symbol)
        elif canonical_market == CANONICAL_MARKET_PSX:
            canonical_symbol = normalize_psx_symbol(symbol)
        elif canonical_market == CANONICAL_MARKET_PMEX:
            canonical_symbol = normalize_pmex_instrument(symbol)
        else:
            raise ValueError(f"unsupported canonical market: {canonical_market!r}")
    except Exception as exc:
        raise ValueError(
            f"symbol {symbol!r} has no reliable canonical form for market {market_id!r}"
        ) from exc
    return canonical_market, canonical_symbol


def position_key_or_raw(market_id: str | None, symbol: str | None) -> tuple[str, str]:
    """Canonical key with a deterministic raw fallback for malformed legacy rows."""
    try:
        return canonical_position_key(market_id, symbol)
    except ValueError:
        return (
            str(market_id or "").strip().lower(),
            str(symbol or "").strip().upper(),
        )


def paper_storage_market_folder(market_id: str | None) -> str:
    """Return the stable storage folder used for a market.

    All Binance Spot aliases share one canonical folder to keep duplicate
    checks and legacy generic-crypto records in the same store.
    """
    clean = str(market_id or "").strip().lower()
    if clean in {"crypto", "crypto:binance", "binance_spot", "binance"}:
        return "crypto"
    return clean


def resolve_paper_storage_dir(
    market_id: str | None,
    *,
    base_dir: str | Path | None = None,
) -> Path:
    """Resolve the canonical on-disk storage folder for a paper market.

    All Binance Spot aliases share the single ``crypto`` folder. Legacy layouts
    stay readable: a base folder that is already the market folder, or that has
    legacy ``orders.jsonl`` files directly in it and no market subfolder, is
    used as-is.
    """
    raw_base = base_dir if base_dir is not None else os.getenv("PAPER_TRADING_STORAGE_DIR", "data/paper_trading")
    root = Path(raw_base).resolve()
    clean = str(market_id or "").strip().lower()
    folder = paper_storage_market_folder(clean)
    if not folder:
        return root
    if root.name.lower() in {folder, clean}:
        return root
    if (root / "orders.jsonl").exists() and not (root / folder).exists():
        return root
    if clean and (root / clean).is_dir() and not (root / folder).exists():
        return root / clean
    return root / folder


def group_open_positions_by_key(positions: Iterable[_T]) -> dict[tuple[str, str], list[_T]]:
    """Group open position rows by canonical venue and symbol."""
    groups: dict[tuple[str, str], list[_T]] = {}
    for row in positions:
        key = position_key_or_raw(
            getattr(row, "market", None),
            getattr(row, "symbol", None),
        )
        groups.setdefault(key, []).append(row)
    return groups
