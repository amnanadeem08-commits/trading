"""Thin PMEX proxy-data backtest adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backtesting import BacktestConfig, BacktestRequest, BacktestRunner, build_backtest_report
from connectors.pmex_foundation import PMEXHistoricalDataProvider
from market_data.models.candle import Candle
from models.pmex_signal import PMEXProxySimulationResult

_PROXY_SIMULATION_WARNING = (
    "Proxy-data simulation only; Yahoo continuous futures proxies are not actual PMEX contract-month P&L."
)


def _bars_to_candles(result) -> tuple[Candle, ...]:
    candles: list[Candle] = []
    for index, bar in enumerate(result.bars):
        candles.append(
            Candle(
                record_id=f"{result.dataset_id}:{index}",
                dataset_id=result.dataset_id,
                symbol_id=result.instrument.symbol_id,
                timestamp=bar.timestamp,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                sequence=index,
            )
        )
    return tuple(candles)


def run_pmex_proxy_backtest(
    symbol: str,
    *,
    provider: PMEXHistoricalDataProvider | None = None,
    lookback_days: int = 365,
    config: BacktestConfig | None = None,
) -> PMEXProxySimulationResult:
    """Replay PMEX proxy candles through the shared deterministic backtest engine."""
    data_provider = provider or PMEXHistoricalDataProvider()
    history = data_provider.fetch_daily_history(
        symbol,
        start=(datetime.now(UTC) - timedelta(days=lookback_days)).date(),
    )
    candles = _bars_to_candles(history)
    request = BacktestRequest(
        symbol_id=history.instrument.symbol_id,
        market_id=history.instrument.market_id,
        timeframe=history.timeframe,
        candles=candles,
        config=config
        or BacktestConfig(
            min_bars_for_signal=35,
            default_quantity=1.0,
            seed=f"pmex-proxy-{history.instrument.canonical_symbol}",
        ),
        strategy_version="pmex-proxy-technical-v1",
    )
    run = BacktestRunner().run(request)
    base_report = build_backtest_report(run, request=request)
    report = base_report.model_copy(
        update={
            "warnings": tuple(base_report.warnings) + (_PROXY_SIMULATION_WARNING,),
            "technical_notes": tuple(base_report.technical_notes)
            + (
                history.instrument.metadata_status,
                "Contract metadata remains unavailable; no margin, leverage, or lot-size P&L is inferred.",
            ),
        }
    )
    return PMEXProxySimulationResult(
        symbol=history.instrument.canonical_symbol,
        provider_symbol=history.instrument.provider_symbol,
        metadata_coverage=history.instrument.metadata_coverage.value,
        report=report,
    )
