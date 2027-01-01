"""Deterministic adapter bridging WinningTraderEngine to the Backtesting V1 runner."""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import TYPE_CHECKING

from backtesting.contracts.trade import BacktestTradeLifecycle
from backtesting.engine.request_builder import make_backtest_assembly_request
from backtesting.engine.runner import BacktestRunner
from models.common import ReproducibilityKey
from models.decision import DecisionSource, DecisionState
from models.market import CANONICAL_MARKET_CRYPTO_BINANCE, normalize_market_id
from models.risk import RiskAssessment
from models.signal import ExplainableSignal, InvalidationRule, Provenance
from signal_engine.assembly.assembler import SignalAssembler
from strategy_builder.examples import (
    bearish_reversal_dip_buyer_strategy,
    bollinger_mean_reversion_strategy,
    ema_crossover_rsi_strategy,
    macd_volume_confirmation_strategy,
)
from winning_trader.contracts.backtest_report import (
    WTSE_PRIMARY_BENCHMARK_ID,
    WTSEBacktestReport,
    WTSEBenchmarkMetric,
    WTSEFactorAttribution,
    WTSERegimeOccupancy,
    WTSERegimePerformance,
    WTSEStrategySelection,
)
from winning_trader.engine.winning_trader_engine import WinningTraderEngine
from winning_trader.ml.concrete_ml_provider import ConcreteMLPredictionProvider
from winning_trader.nlp.concrete_nlp_provider import ConcreteNLPSentimentProvider

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from backtesting.contracts.request import BacktestRequest
    from backtesting.contracts.run import BacktestRunResult
    from backtesting.contracts.trade import BacktestTradeResult
    from market_data.models.candle import Candle
    from strategy_builder.contracts import PositionContext, StrategyDefinition
    from winning_trader.contracts.decision import WTSEDecision


def _equity_curve_max_drawdown_pct(equity_curve: Sequence[float]) -> float:
    """Compute peak-to-trough max drawdown as a percentage of peak equity."""
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]
    max_dd = 0.0
    for equity in equity_curve:
        peak = max(peak, equity)
        if peak > 0.0:
            max_dd = max(max_dd, (peak - equity) / peak)
    return round(max_dd * 100.0, 2)


def default_wtse_backtest_engine() -> WinningTraderEngine:
    """Build a standalone WinningTraderEngine with canonical Sprint-018 strategy routing matrix."""
    engine = WinningTraderEngine(
        ml_provider=ConcreteMLPredictionProvider(min_candles=20),
        nlp_provider=ConcreteNLPSentimentProvider(),
    )
    # Sprint-018 Phase A & C Canonical Matrix:
    # 1. BULLISH and BREAKOUT regimes: Trend-following & momentum
    engine.register_strategy(
        ema_crossover_rsi_strategy(),
        regimes=["BULLISH", "BREAKOUT"],
    )
    engine.register_strategy(
        macd_volume_confirmation_strategy(),
        regimes=["BULLISH", "BREAKOUT"],
    )
    # 2. SIDEWAYS regime: Mean reversion
    engine.register_strategy(
        bollinger_mean_reversion_strategy(),
        regimes=["SIDEWAYS"],
    )
    # 3. BEARISH regime: Confirmed lower-band reclaim spot dip buyer
    engine.register_strategy(
        bearish_reversal_dip_buyer_strategy(market=CANONICAL_MARKET_CRYPTO_BINANCE),
        regimes=["BEARISH"],
    )
    # Note: HIGH_VOLATILITY has no registered strategies (fails closed).
    # Note: UNCERTAIN immediately short-circuits to WAIT with 0 strategy evaluations.
    return engine


def wtse_decision_to_signal(
    decision: WTSEDecision,
    *,
    bar_index: int = 0,
    market_id: str,
    symbol_id: str,
    timeframe: str = "1h",
    strategy_version: str = "1.0.0",
    config_hash: str = "",
) -> ExplainableSignal | None:
    """Map actionable WTSEDecision outcomes into Backtesting V1 ExplainableSignal contracts."""
    if decision.decision_state not in {
        DecisionState.BUY,
        DecisionState.SELL,
        DecisionState.FULL_EXIT,
    }:
        return None

    # 1. Dynamic stop-loss invalidation rule
    stop_ref = decision.stop_loss_reference
    price_level = float(stop_ref) if stop_ref is not None and stop_ref > 0 else None
    invalidation = InvalidationRule(
        condition=(
            f"WTSE dynamic stop loss level {stop_ref} breached"
            if price_level is not None
            else "WTSE trade risk limit breached"
        ),
        price_level=price_level,
    )

    # 2. Extract strategy and factor breakdown
    winning_cand = decision.ranked_candidates[0] if decision.ranked_candidates else None
    indicators_used = ("wtse_composite_score", "market_regime", "risk_reward")

    ref_val = decision.entry_reference if decision.entry_reference is not None else 0.0
    values: dict[str, float | str | int | bool] = {
        "composite_score": round(decision.confidence, 4),
        "market_regime": decision.regime.value,
        "entry_reference": ref_val,
        "reference_price": ref_val,
        "price": ref_val,
        "close": ref_val,
    }
    if decision.stop_loss_reference is not None and decision.stop_loss_reference > 0:
        values["stop_loss_reference"] = float(decision.stop_loss_reference)
    if decision.take_profit_reference is not None and decision.take_profit_reference > 0:
        values["take_profit_reference"] = float(decision.take_profit_reference)
    if decision.position_size is not None and decision.position_size > 0:
        values["position_size"] = float(decision.position_size)
        values["quantity"] = float(decision.position_size)

    trig_rules = None
    if winning_cand and "triggered_rule_ids" in winning_cand.metadata:
        trig_rules = winning_cand.metadata["triggered_rule_ids"]
    elif "triggered_rule_ids" in decision.metadata:
        trig_rules = decision.metadata["triggered_rule_ids"]
    if trig_rules:
        values["triggered_rule_ids"] = (
            ",".join(trig_rules) if isinstance(trig_rules, (list, tuple)) else str(trig_rules)
        )

    if winning_cand:
        for k, v in winning_cand.component_scores.items():
            values[f"factor_{k}"] = round(v, 4)

    # 3. Decision source attribution
    # WTSE core strategies are statistical/technical with ML/NLP advisory enhancement
    decision_source = DecisionSource.STATISTICAL_ONLY

    # 4. Provenance and reproducibility keys
    provenance = Provenance(
        market_id=market_id,
        connector_version="wtse-backtest-1.0.0",
        prompt_version="none",
        strategy_version=strategy_version,
        feature_snapshot_version="wtse-features-1.0.0",
    )
    reproducibility = ReproducibilityKey(
        feature_snapshot_version="wtse-features-1.0.0",
        model_version="none",
        prompt_version="none",
        strategy_version=strategy_version,
        schema_version="1.0.0",
        config_hash=config_hash or "wtse_default",
    )

    # 5. Deterministic signal digest
    signal_digest = hashlib.sha256(
        (
            f"{decision.decision_id}|{symbol_id}|{bar_index}|"
            f"{decision.decision_state.value}|{decision.entry_reference}"
        ).encode()
    ).hexdigest()[:16]

    request = make_backtest_assembly_request(
        signal_id=f"sig-wtse-{signal_digest}",
        symbol_id=symbol_id,
        market_id=market_id,
        decision=decision.decision_state,
        decision_source=decision_source,
        indicators_used=indicators_used,
        indicator_values=values,
        confidence=max(0.01, min(1.0, float(decision.confidence))),
        risk_assessment=RiskAssessment(
            exposure_impact=f"Risk verdict: {decision.risk_verdict}",
            notes="; ".join(decision.rejection_reasons) if decision.rejection_reasons else None,
        ),
        invalidation=invalidation,
        alternative_scenario=decision.explanation,
        provenance=provenance,
        reproducibility=reproducibility,
    )
    return SignalAssembler().assemble(request)


def make_wtse_strategy_evaluator(
    engine: WinningTraderEngine,
    *,
    symbol_id: str,
    market_id: str,
    timeframe: str = "1h",
    available_capital: float = 100_000.0,
    headlines_feed: Sequence[str] | None = None,
    min_bars: int = 35,
    record_decisions: list[WTSEDecision] | None = None,
    fee_pct: float | None = None,
    slippage_pct: float | None = None,
    spread_pct: float | None = None,
    all_in_risk: bool = True,
) -> Callable[..., ExplainableSignal | None]:
    """Create a backtest strategy_evaluator callback executing WinningTraderEngine.analyze."""

    def evaluate(
        window: tuple[Candle, ...],
        *,
        market_id: str,
        bar_index: int,
        strategy_version: str = "1.0.0",
        config_hash: str = "",
        position: PositionContext | None = None,
    ) -> ExplainableSignal | None:
        if len(window) < min_bars:
            return None

        # Look-ahead bias prevention: prefix window strictly bounded by current candle
        as_of = window[-1].timestamp
        canonical_market = normalize_market_id(market_id, fail_closed=False) or market_id
        decision = engine.analyze(
            symbol=symbol_id,
            market=canonical_market,
            candles=window,
            timeframe=timeframe,
            as_of=as_of,
            available_capital=available_capital,
            headlines=headlines_feed,
            current_position=position,
            fee_pct=fee_pct,
            slippage_pct=slippage_pct,
            spread_pct=spread_pct,
            all_in_risk=all_in_risk,
        )

        if record_decisions is not None:
            record_decisions.append(decision)

        return wtse_decision_to_signal(
            decision,
            bar_index=bar_index,
            market_id=canonical_market,
            symbol_id=symbol_id,
            timeframe=timeframe,
            strategy_version=strategy_version,
            config_hash=config_hash,
        )

    return evaluate


class WTSEBacktestAdapter:
    """High-level simulation orchestrator for WTSE multi-factor backtesting."""

    def __init__(self, engine: WinningTraderEngine | None = None) -> None:
        self.engine = engine or default_wtse_backtest_engine()

    def run(
        self,
        request: BacktestRequest,
        *,
        baseline_strategies: Sequence[StrategyDefinition] | None = None,
        headlines_feed: Sequence[str] | None = None,
        include_buy_and_hold: bool = False,
    ) -> WTSEBacktestReport:
        """Execute deterministic historical simulation of WTSE with comparative diagnostics."""
        captured_decisions: list[WTSEDecision] = []

        fee_pct = request.config.commission_bps / 10_000.0
        slippage_pct = request.config.slippage_bps / 10_000.0
        spread_pct = request.config.spread_bps / 10_000.0

        evaluator = make_wtse_strategy_evaluator(
            self.engine,
            symbol_id=request.symbol_id,
            market_id=request.market_id,
            timeframe=request.timeframe,
            available_capital=request.config.initial_cash,
            headlines_feed=headlines_feed,
            min_bars=request.config.min_bars_for_signal,
            record_decisions=captured_decisions,
            fee_pct=fee_pct,
            slippage_pct=slippage_pct,
            spread_pct=spread_pct,
            all_in_risk=True,
        )

        wtse_request = request.model_copy(
            update={
                "strategy_evaluator": evaluator,
                "strategy_definition": None,
            }
        )

        runner = BacktestRunner()
        run_result: BacktestRunResult = runner.run(wtse_request)

        # 1. Compute Regime Occupancy Distribution across simulation
        regimes_count: Counter[str] = Counter()
        for d in captured_decisions:
            regimes_count[d.regime.value] += 1

        total_decisions = max(1, len(captured_decisions))
        regime_occupancy = [
            WTSERegimeOccupancy(
                regime=regime_name,
                bars_count=count,
                percentage=round((count / total_decisions) * 100.0, 2),
            )
            for regime_name, count in sorted(regimes_count.items())
        ]

        # 2. Compute Strategy Selection Distribution
        strat_count: Counter[tuple[str, str]] = Counter()
        for d in captured_decisions:
            if d.decision_state in {DecisionState.BUY, DecisionState.SELL} and d.strategy_id:
                strat_count[(d.strategy_id, d.strategy_name or d.strategy_id)] += 1

        total_signals = max(1, sum(strat_count.values()))
        strategy_selections = [
            WTSEStrategySelection(
                strategy_id=sid,
                strategy_name=sname,
                signals_count=cnt,
                percentage=round((cnt / total_signals) * 100.0, 2),
            )
            for (sid, sname), cnt in sorted(strat_count.items(), key=lambda x: -x[1])
        ]

        # 3. Factor Score Attribution across winning vs losing trades
        winning_scores: list[float] = []
        losing_scores: list[float] = []
        winning_components: Counter[str] = Counter()
        losing_components: Counter[str] = Counter()

        # Build trade decision lookup by timestamp/index
        decisions_by_timestamp = {d.timestamp.isoformat(): d for d in captured_decisions}

        for trade in run_result.trades:
            if trade.entry_at is None:
                continue
            ts_key = trade.entry_at.isoformat()
            matched_d = decisions_by_timestamp.get(ts_key)
            if matched_d is None and captured_decisions:
                matched_d = captured_decisions[0]

            if matched_d is not None:
                cand = matched_d.ranked_candidates[0] if matched_d.ranked_candidates else None
                is_win = trade.net_pnl > 0.0
                if is_win:
                    winning_scores.append(matched_d.confidence)
                    if cand:
                        for comp_name, comp_val in cand.component_scores.items():
                            winning_components[comp_name] += comp_val
                else:
                    losing_scores.append(matched_d.confidence)
                    if cand:
                        for comp_name, comp_val in cand.component_scores.items():
                            losing_components[comp_name] += comp_val

        n_wins = max(1, len(winning_scores))
        n_losses = max(1, len(losing_scores))

        factor_attribution = WTSEFactorAttribution(
            winning_trades_count=len(winning_scores),
            losing_trades_count=len(losing_scores),
            avg_composite_score_wins=(
                round(sum(winning_scores) / n_wins, 4) if winning_scores else 0.0
            ),
            avg_composite_score_losses=(
                round(sum(losing_scores) / n_losses, 4) if losing_scores else 0.0
            ),
            avg_components_wins={k: round(v / n_wins, 4) for k, v in winning_components.items()},
            avg_components_losses={k: round(v / n_losses, 4) for k, v in losing_components.items()},
        )

        # 4. Regime-Partitioned Trade Performance
        trade_regime_map: list[tuple[BacktestTradeResult, str, str]] = []
        trade_strategy_map: dict[str, dict[str, str]] = {}
        for trade in run_result.trades:
            if trade.lifecycle == BacktestTradeLifecycle.REJECTED:
                continue
            signal_bar_idx = (
                max(0, trade.entry_bar_index - 1)
                if request.config.fill_timing == "next_bar_open"
                else trade.entry_bar_index
            )
            signal_ts = (
                request.candles[signal_bar_idx].timestamp.isoformat()
                if signal_bar_idx < len(request.candles)
                else None
            )
            matched_d = decisions_by_timestamp.get(signal_ts) if signal_ts else None
            if matched_d is None and trade.entry_at is not None:
                matched_d = decisions_by_timestamp.get(trade.entry_at.isoformat())

            reg_val = matched_d.regime.value if matched_d else "UNCERTAIN"
            strat_id = matched_d.strategy_id if matched_d and matched_d.strategy_id else "unknown"
            strat_val = (
                (matched_d.strategy_name or matched_d.strategy_id)
                if matched_d and (matched_d.strategy_name or matched_d.strategy_id)
                else "unknown"
            )
            trade_regime_map.append((trade, reg_val, strat_val))
            trade_strategy_map[trade.trade_id] = {
                "strategy_id": strat_id,
                "strategy_name": strat_val,
            }

        all_regimes = sorted(
            list(
                set(regimes_count.keys())
                | {r for _, r, _ in trade_regime_map}
                | {
                    "BEARISH",
                    "BULLISH",
                    "SIDEWAYS",
                    "BREAKOUT",
                    "HIGH_VOLATILITY",
                    "UNCERTAIN",
                }
            )
        )
        occupancy_by_regime = {ro.regime: ro for ro in regime_occupancy}

        regime_performance: list[WTSERegimePerformance] = []
        for reg in all_regimes:
            reg_trades = [t for t, r, _ in trade_regime_map if r == reg]
            reg_strats = sorted(
                list({s for _, r, s in trade_regime_map if r == reg and s != "unknown"})
            )
            n_t = len(reg_trades)
            wins = sum(1 for t in reg_trades if t.net_pnl > 0.0)
            losses = sum(1 for t in reg_trades if t.net_pnl < 0.0)
            win_rate = round((wins / n_t) * 100.0, 2) if n_t > 0 else 0.0
            net_pnl = round(sum(t.net_pnl for t in reg_trades), 2)
            gross_pnl = round(sum(t.gross_pnl for t in reg_trades), 2)
            comm = round(sum(t.commission for t in reg_trades), 2)
            slip = round(sum(t.slippage for t in reg_trades), 2)
            fees = round(sum(t.fees for t in reg_trades), 2)
            gross_win = sum(t.net_pnl for t in reg_trades if t.net_pnl > 0.0)
            gross_loss = abs(sum(t.net_pnl for t in reg_trades if t.net_pnl < 0.0))
            pf = (
                round(gross_win / gross_loss, 2)
                if gross_loss > 0.0
                else (round(gross_win, 2) if gross_win > 0.0 else None)
            )
            expectancy = round(net_pnl / n_t, 2) if n_t > 0 else 0.0
            durations = [
                (t.exit_bar_index - t.entry_bar_index)
                for t in reg_trades
                if t.exit_bar_index is not None and t.entry_bar_index is not None
            ]
            avg_holding = round(sum(durations) / len(durations), 1) if durations else 0.0

            cum_equity = 0.0
            peak_equity = 0.0
            max_dd_val = 0.0
            for t in reg_trades:
                cum_equity += t.net_pnl
                if cum_equity > peak_equity:
                    peak_equity = cum_equity
                dd = peak_equity - cum_equity
                if dd > max_dd_val:
                    max_dd_val = dd
            max_dd_pct = (
                round((max_dd_val / request.config.initial_cash) * 100.0, 2)
                if request.config.initial_cash > 0.0
                else 0.0
            )

            occ = occupancy_by_regime.get(reg)
            bars_cnt = occ.bars_count if occ else 0
            occ_pct = occ.percentage if occ else 0.0

            regime_performance.append(
                WTSERegimePerformance(
                    regime=reg,
                    bars_count=bars_cnt,
                    occupancy_pct=occ_pct,
                    total_trades=n_t,
                    winning_trades=wins,
                    losing_trades=losses,
                    win_rate_pct=win_rate,
                    net_pnl=net_pnl,
                    gross_pnl=gross_pnl,
                    fees=fees,
                    commission=comm,
                    slippage=slip,
                    profit_factor=pf,
                    expectancy=expectancy,
                    avg_holding_bars=avg_holding,
                    max_drawdown_pct=max_dd_pct,
                    strategies_used=reg_strats,
                )
            )

        # 5. Baseline Comparisons
        benchmark_comparisons: list[WTSEBenchmarkMetric] = [
            WTSEBenchmarkMetric(
                strategy_id=WTSE_PRIMARY_BENCHMARK_ID,
                strategy_name="WinningTraderEngine (Multi-Factor)",
                total_trades=run_result.summary.total_trades,
                winning_trades=run_result.summary.wins,
                losing_trades=run_result.summary.losses,
                win_rate_pct=round((run_result.summary.win_rate or 0.0) * 100.0, 2),
                net_pnl=round(run_result.summary.net_pnl, 2),
                max_drawdown_pct=_equity_curve_max_drawdown_pct(run_result.equity_curve),
                profit_factor=run_result.summary.profit_factor,
            )
        ]

        # Buy and Hold Benchmark
        if include_buy_and_hold and request.candles:
            first_c = request.candles[0]
            last_c = request.candles[-1]
            entry_p = float(first_c.close)
            exit_p = float(last_c.close)
            friction_bps = request.config.spread_bps + request.config.slippage_bps
            entry_fill = entry_p * (1.0 + friction_bps / 10000.0)
            exit_fill = exit_p * (1.0 - friction_bps / 10000.0)
            qty = request.config.initial_cash / entry_fill if entry_fill > 0 else 0.0
            comm_rate = request.config.commission_bps / 10000.0
            fees = (request.config.initial_cash * comm_rate) + (qty * exit_fill * comm_rate)
            bh_net_pnl = (qty * (exit_fill - entry_fill)) - fees

            peak = entry_p
            max_dd = 0.0
            for c in request.candles:
                p = float(c.close)
                if p > peak:
                    peak = p
                elif peak > 0.0:
                    dd = (peak - p) / peak
                    if dd > max_dd:
                        max_dd = dd

            bh_win = bh_net_pnl > 0.0
            benchmark_comparisons.append(
                WTSEBenchmarkMetric(
                    strategy_id="buy_and_hold",
                    strategy_name="Buy and Hold Benchmark",
                    total_trades=1,
                    winning_trades=1 if bh_win else 0,
                    losing_trades=0 if bh_win else 1,
                    win_rate_pct=100.0 if bh_win else 0.0,
                    net_pnl=round(bh_net_pnl, 2),
                    max_drawdown_pct=round(max_dd * 100.0, 2),
                    profit_factor=None,
                )
            )

        if baseline_strategies:
            for strat in baseline_strategies:
                base_req = request.model_copy(
                    update={
                        "strategy_evaluator": None,
                        "strategy_definition": strat,
                    }
                )
                base_res = runner.run(base_req)
                benchmark_comparisons.append(
                    WTSEBenchmarkMetric(
                        strategy_id=strat.strategy_id,
                        strategy_name=strat.name,
                        total_trades=base_res.summary.total_trades,
                        winning_trades=base_res.summary.wins,
                        losing_trades=base_res.summary.losses,
                        win_rate_pct=round((base_res.summary.win_rate or 0.0) * 100.0, 2),
                        net_pnl=round(base_res.summary.net_pnl, 2),
                        max_drawdown_pct=_equity_curve_max_drawdown_pct(base_res.equity_curve),
                        profit_factor=base_res.summary.profit_factor,
                    )
                )

        return WTSEBacktestReport(
            run_id=run_result.run_id,
            symbol_id=request.symbol_id,
            market_id=request.market_id,
            timeframe=request.timeframe,
            total_candles=len(request.candles),
            summary=run_result.summary,
            regime_occupancy=regime_occupancy,
            strategy_selections=strategy_selections,
            factor_attribution=factor_attribution,
            benchmark_comparisons=benchmark_comparisons,
            regime_performance=regime_performance,
            trades=tuple(run_result.trades),
            metadata={
                "decisions_count": len(captured_decisions),
                "fill_timing": request.config.fill_timing,
                "initial_cash": request.config.initial_cash,
                "spread_bps": request.config.spread_bps,
                "slippage_bps": request.config.slippage_bps,
                "commission_bps": request.config.commission_bps,
                "trade_strategy_attribution": trade_strategy_map,
            },
        )
