"""On-demand CLI runner for WTSE Controlled Forward Paper-Trading Campaign (Sprint-014 / TASK-WTSE-009).

Executes discrete, episodic forward paper-trading evaluation batches across Crypto Spot
and PSX equity universes. Enforces:
- Hardcoded safety invariant: LIVE_TRADING_ENABLED=False.
- Explicit opt-in flag (--execute-paper-trades) required for simulated order execution.
- Minimum 20-candle validation and stale data protection.
- PSX exchange session hours and holiday calendar restrictions.
- PMEX fail-closed enforcement.
- Forward prediction auto-logging (1h, 4h, 24h) to durable validation store.
- Deterministic multi-strategy performance attribution reconciliation.
- Optional prediction calibration scorecard generation.
- Zero autonomous background loops or daemons.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any, Sequence

# Ensure repository root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.runtime import get_shared_wtse_engine, resolve_wtse_candles
from config.settings import get_settings
from market_data.models.candle import Candle
from models.decision import DecisionState
from paper_trading.market_session import is_psx_market, validate_market_session
from paper_trading.storage.file_store import FilePaperTradingStore
from prediction_validation.engine.file_store import FilePredictionValidationStore
from prediction_validation.reporting.scorecard import ValidationScorecardGenerator
from winning_trader.adapters.paper_trading import (
    WTSEPaperTradeResult,
    WTSEPaperTradeStatus,
    auto_paper_trade_wtse_decision,
    load_current_position_for_engine,
)
from winning_trader.contracts.decision import WTSEDecision
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.regime.regime_state import MarketRegime
from winning_trader.reporting.prediction_logging import log_wtse_directional_predictions
from winning_trader.reporting.strategy_performance import (
    MultiStrategyPerformanceReport,
    compute_strategy_performance_summary,
)
from winning_trader.reporting.traceability import (
    WTSETraceabilityRecord,
    get_wtse_traceability_record,
)

logger = logging.getLogger("wtse_forward_campaign")

DEFAULT_CRYPTO_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT"]
DEFAULT_PSX_SYMBOLS = ["ENGRO.KA", "SYS.KA", "LUCK.KA", "HUBC.KA", "OGDC.KA"]


@dataclass(frozen=True)
class SymbolExecutionOutcome:
    """Summary record of a single symbol's evaluation in the campaign batch."""

    symbol: str
    market: str
    decision_id: str
    decision_state: str
    regime: str
    confidence: float
    strategy_id: str | None
    strategy_name: str | None
    data_quality_ok: bool
    risk_verdict: str
    paper_executed: bool
    paper_status: str
    order_id: str | None = None
    fill_id: str | None = None
    fill_price: float | None = None
    reasons: tuple[str, ...] = ()
    predictions_logged: bool = False
    prediction_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CampaignBatchReport:
    """Structured aggregate report produced by an episodic forward campaign run."""

    as_of: datetime
    execute_paper_trades: bool
    auto_log_predictions: bool
    total_evaluated: int
    directional_decisions: int
    executed_trades: int
    skipped_trades: int
    rejected_trades: int
    outcomes: tuple[SymbolExecutionOutcome, ...]
    strategy_performance: dict[str, Any]
    scorecard_summary: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "execute_paper_trades": self.execute_paper_trades,
            "auto_log_predictions": self.auto_log_predictions,
            "total_evaluated": self.total_evaluated,
            "directional_decisions": self.directional_decisions,
            "executed_trades": self.executed_trades,
            "skipped_trades": self.skipped_trades,
            "rejected_trades": self.rejected_trades,
            "outcomes": [asdict(o) for o in self.outcomes],
            "strategy_performance": self.strategy_performance,
            "scorecard_summary": self.scorecard_summary,
        }


def run_forward_campaign_batch(
    *,
    market: str = "all",
    symbols: Sequence[str] | None = None,
    timeframe: str = "1h",
    available_capital: float = 100_000.0,
    execute_paper_trades: bool = False,
    auto_log_predictions: bool = True,
    as_of: datetime | None = None,
    paper_store: FilePaperTradingStore | None = None,
    validation_store: FilePredictionValidationStore | None = None,
    candles_by_symbol: dict[str, Sequence[Candle]] | None = None,
    evaluate_scorecard: bool = False,
    engine: WinningTraderEngine | None = None,
) -> CampaignBatchReport:
    """Execute an episodic on-demand forward evaluation batch across specified universe.

    Strict Safety Invariants:
    - LIVE_TRADING_ENABLED=False invariant asserted.
    - Zero live broker connections.
    - Dry-run by default unless execute_paper_trades=True.
    - Market session gating enforced for PSX continuous hours.
    - PMEX strictly rejected as fail-closed.
    - Minimum 20-candle threshold strictly required.
    """
    settings = get_settings()
    assert not getattr(
        settings, "live_trading_enabled", False
    ), "FATAL: LIVE_TRADING_ENABLED must be False."

    eval_as_of = as_of if as_of is not None else datetime.now(UTC)
    if eval_as_of.tzinfo is None:
        eval_as_of = eval_as_of.replace(tzinfo=UTC)

    # Determine universe items: tuple of (symbol, market)
    items_to_evaluate: list[tuple[str, str]] = []
    norm_market = market.strip().lower()

    if symbols:
        for s in symbols:
            s_clean = s.strip()
            if "/" in s_clean or s_clean.endswith("USDT"):
                mkt = "binance_spot"
            elif s_clean.endswith(".KA"):
                mkt = "psx"
            elif norm_market != "all":
                mkt = norm_market
            else:
                mkt = "binance_spot"
            items_to_evaluate.append((s_clean, mkt))
    else:
        if norm_market in {"all", "binance_spot", "crypto"}:
            for s in DEFAULT_CRYPTO_SYMBOLS:
                items_to_evaluate.append((s, "binance_spot"))
        if norm_market in {"all", "psx"}:
            for s in DEFAULT_PSX_SYMBOLS:
                items_to_evaluate.append((s, "psx"))
        if norm_market == "pmex":
            items_to_evaluate.append(("GOLD", "pmex"))

    resolved_engine = engine or get_shared_wtse_engine()
    if paper_store is not None:
        p_store = paper_store
    else:
        p_base_dir = Path(
            os.getenv("PAPER_TRADING_STORAGE_DIR", "data/paper_trading")
        ).resolve()
        p_store = FilePaperTradingStore(base_dir=p_base_dir)

    if validation_store is not None:
        v_store = validation_store
    else:
        v_base_dir = Path(
            os.getenv("PREDICTION_VALIDATION_STORAGE_DIR", "data/prediction_validation")
        ).resolve()
        v_store = FilePredictionValidationStore(base_dir=v_base_dir)

    outcomes: list[SymbolExecutionOutcome] = []
    executed_count = 0
    skipped_count = 0
    rejected_count = 0
    directional_count = 0

    for sym, mkt in items_to_evaluate:
        # 1. Resolve candles
        if candles_by_symbol and sym in candles_by_symbol:
            candles = tuple(candles_by_symbol[sym])
        else:
            candles = resolve_wtse_candles(
                symbol=sym,
                market=mkt,
                timeframe=timeframe,
                limit=100,
                as_of=eval_as_of,
            )

        # 2. Market fail-closed gate
        if mkt.lower() == "pmex":
            pmex_msg = "PMEX market data and execution are unsupported (fail-closed)."
            dec = WTSEDecision(
                symbol=sym,
                market=mkt,
                regime=MarketRegime.UNCERTAIN,
                decision_state=DecisionState.WAIT,
                explanation=pmex_msg,
                data_quality_ok=False,
                confidence=0.0,
                rejection_reasons=("pmex_unsupported", pmex_msg),
            )
        # 3. Minimum 20-candle enforcement
        elif len(candles) < 20:
            candle_msg = f"insufficient_candles: got {len(candles)}, minimum 20 required"
            dec = WTSEDecision(
                symbol=sym,
                market=mkt,
                regime=MarketRegime.UNCERTAIN,
                decision_state=DecisionState.WAIT,
                explanation=candle_msg,
                data_quality_ok=False,
                confidence=0.0,
                rejection_reasons=("insufficient_candles", candle_msg),
            )
        # 4. Analyze via Engine
        else:
            current_position = load_current_position_for_engine(sym, mkt, store=p_store)
            dec = resolved_engine.analyze(
                symbol=sym,
                market=mkt,
                candles=candles,
                timeframe=timeframe,
                as_of=eval_as_of,
                available_capital=available_capital,
                current_position=current_position,
            )

        is_directional = dec.decision_state in {DecisionState.BUY, DecisionState.SELL}
        if is_directional:
            directional_count += 1

        # 5. Independent Prediction Validation Logging (TASK-WTSE-012)
        # Decoupled from paper-trade execution: logs whenever a verified directional forecast exists.
        pred_logged = False
        pred_ids: tuple[str, ...] = ()
        if auto_log_predictions and v_store is not None:
            pred_res = log_wtse_directional_predictions(
                dec,
                store=v_store,
                timeframe=timeframe,
            )
            pred_logged = pred_res.logged
            pred_ids = pred_res.prediction_ids

        # 6. Paper execution if opted-in
        paper_executed = False
        paper_status = "DRY_RUN_ONLY"
        order_id = None
        fill_id = None
        fill_price = None
        reasons = tuple(dec.rejection_reasons)

        if execute_paper_trades:
            pt_res = auto_paper_trade_wtse_decision(
                dec,
                store=p_store,
                settings=settings,
                enabled=True,
                auto_log_predictions=False,
                prediction_store=v_store,
            )
            paper_executed = pt_res.executed
            paper_status = pt_res.status.value
            order_id = pt_res.order_id
            fill_id = pt_res.fill_id
            fill_price = pt_res.fill_price
            if pt_res.reasons:
                reasons = pt_res.reasons

            if paper_executed:
                executed_count += 1
            elif "SKIPPED" in paper_status:
                skipped_count += 1
            else:
                rejected_count += 1

        outcomes.append(
            SymbolExecutionOutcome(
                symbol=sym,
                market=mkt,
                decision_id=dec.decision_id,
                decision_state=dec.decision_state.value,
                regime=dec.regime.value,
                confidence=round(dec.confidence, 4),
                strategy_id=dec.strategy_id,
                strategy_name=dec.strategy_name,
                data_quality_ok=dec.data_quality_ok,
                risk_verdict=str(dec.risk_verdict),
                paper_executed=paper_executed,
                paper_status=paper_status,
                order_id=order_id,
                fill_id=fill_id,
                fill_price=fill_price,
                reasons=reasons,
                predictions_logged=pred_logged,
                prediction_ids=pred_ids,
            )
        )

    # 6. Reconcile strategy performance attribution
    strat_report = compute_strategy_performance_summary(
        store=p_store,
        validation_store=v_store,
        initial_equity=available_capital,
    )
    strat_perf_dict = strat_report.model_dump()

    # 7. Optional Scorecard Generation
    scorecard_summary = None
    if evaluate_scorecard and v_store is not None:
        try:
            preds = v_store.list_predictions()
            outcomes_list = v_store.list_outcomes()
            card = ValidationScorecardGenerator.generate(
                preds,
                outcomes_list,
                as_of=eval_as_of,
            )
            scorecard_summary = {
                "total_predictions": card.total_predictions,
                "validated_count": card.validated_count,
                "correct_count": card.correct_count,
                "incorrect_count": card.incorrect_count,
                "overall_accuracy": card.overall_accuracy,
                "overall_brier_score": card.overall_brier_score,
                "by_horizon": {k: v.model_dump() for k, v in card.by_horizon.items()},
            }
        except Exception as exc:
            logger.warning("Scorecard generation failed: %s", exc)

    return CampaignBatchReport(
        as_of=eval_as_of,
        execute_paper_trades=execute_paper_trades,
        auto_log_predictions=auto_log_predictions,
        total_evaluated=len(items_to_evaluate),
        directional_decisions=directional_count,
        executed_trades=executed_count,
        skipped_trades=skipped_count,
        rejected_trades=rejected_count,
        outcomes=tuple(outcomes),
        strategy_performance=strat_perf_dict,
        scorecard_summary=scorecard_summary,
    )


def print_campaign_tearsheet(report: CampaignBatchReport) -> None:
    """Print readable ASCII terminal tearsheet detailing batch execution outcomes."""
    mode_str = (
        "ACTIVE FORWARD EXECUTION (SIMULATED)"
        if report.execute_paper_trades
        else "DRY-RUN ANALYSIS ONLY (ZERO MUTATIONS)"
    )

    print("\n" + "=" * 80)
    print("WTSE CONTROLLED FORWARD PAPER-TRADING CAMPAIGN TEARSHEET")
    print(f"Timestamp (UTC): {report.as_of.isoformat()} | Mode: {mode_str}")
    print("=" * 80)

    print(f"\n[1] BATCH SUMMARY")
    print(f"  Total Assets Evaluated:  {report.total_evaluated}")
    print(f"  Directional Signals:     {report.directional_decisions}")
    print(f"  Simulated Fills:         {report.executed_trades}")
    print(f"  Skipped (Session/Dup):   {report.skipped_trades}")
    print(f"  Rejected (Risk/Cash):    {report.rejected_trades}")

    print(f"\n[2] SYMBOL EVALUATION OUTCOMES")
    row_fmt = "  {:<12} {:<14} {:<10} {:<12} {:<8} {:<24} {:<18}"
    print(row_fmt.format("Symbol", "Market", "Regime", "State", "Conf", "Strategy", "Execution Status"))
    print("  " + "-" * 105)
    for o in report.outcomes:
        s_name = o.strategy_name or "None"
        if len(s_name) > 22:
            s_name = s_name[:20] + ".."
        conf_str = f"{o.confidence * 100:.1f}%"
        print(row_fmt.format(o.symbol, o.market, o.regime, o.decision_state, conf_str, s_name, o.paper_status))

    print(f"\n[3] STRATEGY-LEVEL PERFORMANCE ATTRIBUTION")
    strats = report.strategy_performance.get("strategies", [])
    if strats:
        s_fmt = "  {:<26} {:<8} {:<10} {:<12} {:<12} {:<12}"
        print(s_fmt.format("Strategy Name", "Trades", "Win Rate", "Net PnL", "Profit Factor", "Fees & Drag"))
        print("  " + "-" * 85)
        for s in strats:
            wr_str = f"{s.get('win_rate', 0.0) * 100:.1f}%"
            pnl_str = f"${s.get('net_realized_pnl', 0.0):,.2f}"
            pf_str = f"{s.get('profit_factor', 0.0):.2f}"
            fees_str = f"${s.get('total_fees_and_costs', 0.0):,.2f}"
            print(s_fmt.format(s.get("strategy_name", "Unknown"), s.get("total_trades", 0), wr_str, pnl_str, pf_str, fees_str))
    else:
        print("  No closed trades attributed to registered strategies yet in durable store.")

    unattributed = report.strategy_performance.get("unattributed")
    if unattributed and unattributed.get("total_trades", 0) > 0:
        print(
            f"  [UNATTRIBUTED] Trades: {unattributed.get('total_trades', 0)} | "
            f"Net PnL: ${unattributed.get('net_realized_pnl', 0.0):,.2f} | "
            f"Fees: ${unattributed.get('total_fees_and_costs', 0.0):,.2f}"
        )

    if report.scorecard_summary:
        print(f"\n[4] PREDICTION CALIBRATION SCORECARD")
        sc = report.scorecard_summary
        acc_str = f"{sc.get('overall_accuracy', 0.0) * 100:.1f}%" if sc.get('overall_accuracy') is not None else "N/A"
        brier_str = f"{sc.get('overall_brier_score', 0.0):.4f}" if sc.get('overall_brier_score') is not None else "N/A"
        print(f"  Total Validated:   {sc.get('validated_count', 0)}")
        print(f"  Directional Acc:   {acc_str}")
        print(f"  Brier Score:       {brier_str}")

    print("\n" + "=" * 80)
    print("SAFETY NOTICE: All trades are simulated in local paper storage. LIVE_TRADING_ENABLED=False.")
    print("=" * 80 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="WTSE Controlled Forward Paper-Trading Campaign CLI")
    parser.add_argument("--market", choices=["all", "binance_spot", "psx", "pmex"], default="all")
    parser.add_argument("--symbols", type=str, default=None, help="Comma-separated symbols")
    parser.add_argument("--timeframe", type=str, default="1h")
    parser.add_argument("--capital", type=float, default=100_000.0)
    parser.add_argument(
        "--execute-paper-trades",
        action="store_true",
        default=False,
        help="Explicitly enable simulated order execution (default: False / dry-run)",
    )
    parser.add_argument(
        "--auto-log-predictions",
        action="store_true",
        default=True,
        help="Auto-log forward predictions to validation store (default: True)",
    )
    parser.add_argument(
        "--evaluate-scorecard",
        action="store_true",
        default=False,
        help="Evaluate expired predictions and print calibration scorecard",
    )
    parser.add_argument("--output-json", type=str, default=None, help="Save report to JSON file")
    args = parser.parse_args()

    sym_list = [s.strip() for s in args.symbols.split(",")] if args.symbols else None

    report = run_forward_campaign_batch(
        market=args.market,
        symbols=sym_list,
        timeframe=args.timeframe,
        available_capital=args.capital,
        execute_paper_trades=args.execute_paper_trades,
        auto_log_predictions=args.auto_log_predictions,
        evaluate_scorecard=args.evaluate_scorecard,
    )

    print_campaign_tearsheet(report)

    if args.output_json:
        out_p = Path(args.output_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        print(f"Batch report saved to: {out_p}")


if __name__ == "__main__":
    main()
