"""Concrete risk management engine for Winning Trader Strategy Engine."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import math
import uuid

from pydantic import Field
import yaml

from models.common import PlatformModel, UTCDateTime, utc_now
from risk.engine.risk_context import RiskContext
from risk.engine.risk_engine import RiskEngine
from risk.engine.risk_result import RiskResult
from risk.engine.risk_state import RiskState


class WTSERiskEvaluation(PlatformModel):
    """Detailed risk assessment outcome for trade sizing and validation."""

    is_approved: bool
    position_size: float = Field(ge=0.0)
    position_value: float = Field(ge=0.0)
    stop_loss_distance: float = Field(ge=0.0)
    reward_to_risk: float = Field(ge=0.0)
    risk_amount: float = Field(ge=0.0)
    estimated_fees: float = Field(ge=0.0, default=0.0)
    all_in_risk_amount: float = Field(ge=0.0, default=0.0)
    rejection_reasons: tuple[str, ...] = Field(default_factory=tuple)
    risk_score: float = Field(ge=0.0, le=1.0, default=1.0)
    evaluated_at: UTCDateTime = Field(default_factory=utc_now)


class WTSERiskEngine(RiskEngine):
    """Concrete RiskEngine implementation providing ATR/% position sizing and constraint gates."""

    def __init__(
        self,
        *,
        config_path: Path | str | None = None,
        default_risk_pct: float | None = None,
        max_portfolio_risk_pct: float | None = None,
        min_trade_size: float | None = None,
        max_position_size: float | None = None,
        min_reward_to_risk: float | None = None,
        max_exposure_per_asset_pct: float | None = None,
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        spread_pct: float | None = None,
        all_in_risk: bool = False,
    ) -> None:
        self.default_risk_pct = 0.01
        self.max_portfolio_risk_pct = 0.05
        self.min_trade_size = 10.0
        self.max_position_size = 100000.0
        self.min_reward_to_risk = 1.5
        self.max_exposure_per_asset_pct = 0.20
        self.fee_pct = 0.0
        self.slippage_pct = 0.0
        self.spread_pct = 0.0
        self.all_in_risk = all_in_risk

        if config_path is not None:
            self._load_config(Path(config_path))
        else:
            default_cfg = Path("config/winning_trader.yaml")
            if default_cfg.exists():
                self._load_config(default_cfg)

        if default_risk_pct is not None:
            self.default_risk_pct = default_risk_pct
        if max_portfolio_risk_pct is not None:
            self.max_portfolio_risk_pct = max_portfolio_risk_pct
        if min_trade_size is not None:
            self.min_trade_size = min_trade_size
        if max_position_size is not None:
            self.max_position_size = max_position_size
        if min_reward_to_risk is not None:
            self.min_reward_to_risk = min_reward_to_risk
        if max_exposure_per_asset_pct is not None:
            self.max_exposure_per_asset_pct = max_exposure_per_asset_pct
        if fee_pct is not None:
            self.fee_pct = fee_pct
        if slippage_pct is not None:
            self.slippage_pct = slippage_pct
        if spread_pct is not None:
            self.spread_pct = spread_pct

    def _load_config(self, path: Path) -> None:
        try:
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict) and "risk" in data:
                cfg = data["risk"]
                self.default_risk_pct = float(cfg.get("default_risk_pct", self.default_risk_pct))
                self.max_portfolio_risk_pct = float(
                    cfg.get("max_portfolio_risk_pct", self.max_portfolio_risk_pct)
                )
                self.min_trade_size = float(cfg.get("min_trade_size", self.min_trade_size))
                self.max_position_size = float(cfg.get("max_position_size", self.max_position_size))
                self.min_reward_to_risk = float(cfg.get("min_reward_to_risk", self.min_reward_to_risk))
                self.max_exposure_per_asset_pct = float(
                    cfg.get("max_exposure_per_asset_pct", self.max_exposure_per_asset_pct)
                )
                self.fee_pct = float(cfg.get("fee_pct", self.fee_pct))
                self.slippage_pct = float(cfg.get("slippage_pct", self.slippage_pct))
                self.spread_pct = float(cfg.get("spread_pct", self.spread_pct))
                self.all_in_risk = bool(cfg.get("all_in_risk", self.all_in_risk))
        except Exception:
            pass

    def engine_id(self) -> str:
        return "wtse_risk_engine"

    def name(self) -> str:
        return "Winning Trader Risk Engine"

    def version(self) -> str:
        return "1.0.0"

    def evaluate_trade(
        self,
        *,
        available_capital: float,
        entry_price: float,
        stop_loss_price: float,
        take_profit_price: float,
        portfolio_value: float | None = None,
        existing_exposure: float = 0.0,
        risk_pct: float | None = None,
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        spread_pct: float | None = None,
        all_in_risk: bool | None = None,
    ) -> WTSERiskEvaluation:
        """Evaluate trade parameters, compute position size, and check all risk gates."""
        rejection_reasons: list[str] = []
        eff_risk_pct = risk_pct if risk_pct is not None else self.default_risk_pct
        eff_portfolio_value = portfolio_value if portfolio_value is not None else available_capital
        eff_fee_pct = max(0.0, fee_pct if fee_pct is not None else self.fee_pct)
        eff_slippage_pct = max(0.0, slippage_pct if slippage_pct is not None else self.slippage_pct)
        eff_spread_pct = max(0.0, spread_pct if spread_pct is not None else getattr(self, "spread_pct", 0.0))
        eff_all_in = all_in_risk if all_in_risk is not None else self.all_in_risk

        if available_capital <= 0:
            return WTSERiskEvaluation(
                is_approved=False,
                position_size=0.0,
                position_value=0.0,
                stop_loss_distance=0.0,
                reward_to_risk=0.0,
                risk_amount=0.0,
                estimated_fees=0.0,
                all_in_risk_amount=0.0,
                rejection_reasons=("Available capital must be strictly positive",),
                risk_score=0.0,
            )

        if entry_price <= 0:
            return WTSERiskEvaluation(
                is_approved=False,
                position_size=0.0,
                position_value=0.0,
                stop_loss_distance=0.0,
                reward_to_risk=0.0,
                risk_amount=0.0,
                estimated_fees=0.0,
                all_in_risk_amount=0.0,
                rejection_reasons=("Entry price must be strictly positive",),
                risk_score=0.0,
            )

        sl_distance = abs(entry_price - stop_loss_price)
        if sl_distance <= 0:
            return WTSERiskEvaluation(
                is_approved=False,
                position_size=0.0,
                position_value=0.0,
                stop_loss_distance=0.0,
                reward_to_risk=0.0,
                risk_amount=0.0,
                estimated_fees=0.0,
                all_in_risk_amount=0.0,
                rejection_reasons=("Stop loss distance must be positive",),
                risk_score=0.0,
            )

        reward = abs(take_profit_price - entry_price)
        rr_ratio = reward / sl_distance

        if rr_ratio < self.min_reward_to_risk:
            rejection_reasons.append(
                f"Reward-to-risk ratio {rr_ratio:.2f} is below minimum requirement of {self.min_reward_to_risk:.2f}"
            )

        # Check existing portfolio exposure before new trade
        if eff_portfolio_value > 0 and (existing_exposure / eff_portfolio_value) >= (self.max_exposure_per_asset_pct - 1e-9):
            rejection_reasons.append(
                f"Existing asset exposure {existing_exposure / eff_portfolio_value * 100:.1f}% "
                f"already meets or exceeds exposure limit of {self.max_exposure_per_asset_pct * 100:.1f}%"
            )

        # Risk budget: 1.0% (or specified risk_pct) of available capital
        risk_budget = available_capital * eff_risk_pct

        # Transaction cost, slippage, and spread friction per unit when exiting at stop loss
        total_friction_rate = eff_fee_pct + eff_slippage_pct + eff_spread_pct
        friction_per_unit = total_friction_rate * (entry_price + stop_loss_price)

        if eff_all_in:
            effective_loss_per_unit = sl_distance + friction_per_unit
            if effective_loss_per_unit <= 0:
                unit_size = 0.0
            else:
                unit_size = risk_budget / effective_loss_per_unit
        else:
            unit_size = risk_budget / sl_distance

        pos_val = unit_size * entry_price

        # Determine maximum allowed position value under exposure, single-position, and capital ceilings
        max_exposure_val = float("inf")
        if eff_portfolio_value > 0:
            max_exposure_val = max(0.0, eff_portfolio_value * self.max_exposure_per_asset_pct - existing_exposure)

        pos_val_cap = min(self.max_position_size, available_capital, max_exposure_val)

        # If risk-sized position exceeds exposure, capital, or position cap, reduce (clip) to ceiling
        if pos_val > pos_val_cap:
            pos_val = pos_val_cap
            unit_size = pos_val / entry_price

        # Ensure unit_size respects risk budget when all_in_risk is active
        if eff_all_in and (sl_distance + friction_per_unit) > 0:
            max_budget_units = risk_budget / (sl_distance + friction_per_unit)
            if unit_size > max_budget_units:
                unit_size = max_budget_units
                pos_val = unit_size * entry_price

        # Quantify price risk, estimated fees, and all-in risk amount
        nominal_risk = unit_size * sl_distance
        estimated_fees = unit_size * friction_per_unit
        all_in_risk_amount = nominal_risk + estimated_fees
        risk_amount = nominal_risk

        # Check minimum trade size after clipping
        if pos_val < self.min_trade_size:
            rejection_reasons.append(
                f"Calculated position value {pos_val:.2f} is below minimum trade size {self.min_trade_size:.2f}"
            )

        # Check capital availability
        if pos_val > available_capital:
            rejection_reasons.append(
                f"Required position value {pos_val:.2f} exceeds available capital {available_capital:.2f}"
            )

        # Check portfolio concentration/exposure limit
        total_exp = existing_exposure + pos_val
        if eff_portfolio_value > 0:
            exp_pct = total_exp / eff_portfolio_value
            if exp_pct > self.max_exposure_per_asset_pct + 1e-6:
                rejection_reasons.append(
                    f"Total asset exposure {exp_pct * 100:.1f}% exceeds limit of {self.max_exposure_per_asset_pct * 100:.1f}%"
                )

        # Check that all-in risk ceiling is preserved if all_in_risk is active
        if eff_all_in and all_in_risk_amount > risk_budget + 1e-6:
            rejection_reasons.append(
                f"All-in risk amount {all_in_risk_amount:.2f} exceeds risk budget {risk_budget:.2f}"
            )

        is_approved = len(rejection_reasons) == 0
        risk_score = 1.0 if is_approved else 0.0

        ret_unit_size = round(unit_size, 4)
        if eff_all_in and (ret_unit_size * (sl_distance + friction_per_unit)) > (risk_budget + 1e-9):
            ret_unit_size = math.floor(unit_size * 10000.0) / 10000.0
        ret_pos_val = round(ret_unit_size * entry_price, 2)
        ret_risk_amt = round(ret_unit_size * sl_distance, 2)
        ret_est_fees = round(ret_unit_size * friction_per_unit, 2)
        ret_all_in = round(ret_risk_amt + ret_est_fees, 2)

        return WTSERiskEvaluation(
            is_approved=is_approved,
            position_size=ret_unit_size,
            position_value=ret_pos_val,
            stop_loss_distance=round(sl_distance, 4),
            reward_to_risk=round(rr_ratio, 2),
            risk_amount=ret_risk_amt,
            estimated_fees=ret_est_fees,
            all_in_risk_amount=ret_all_in,
            rejection_reasons=tuple(rejection_reasons),
            risk_score=risk_score,
        )

    def assess(self, context: RiskContext) -> RiskResult:
        """Implement abstract RiskEngine interface using RiskContext."""
        risk_id = f"wtse-risk-{uuid.uuid4().hex[:12]}"
        input_data = context.input_data

        available_capital = float(input_data.get("available_capital", 10000.0))
        entry_price = float(input_data.get("entry_price", 100.0))
        stop_loss_price = float(input_data.get("stop_loss_price", 95.0))
        take_profit_price = float(input_data.get("take_profit_price", 110.0))
        portfolio_val = float(input_data.get("portfolio_value", available_capital))
        existing_exp = float(input_data.get("existing_exposure", 0.0))
        risk_pct_in = input_data.get("risk_pct")
        fee_pct_in = input_data.get("fee_pct")
        slippage_pct_in = input_data.get("slippage_pct")
        spread_pct_in = input_data.get("spread_pct")
        all_in_risk_in = input_data.get("all_in_risk")

        eval_res = self.evaluate_trade(
            available_capital=available_capital,
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            portfolio_value=portfolio_val,
            existing_exposure=existing_exp,
            risk_pct=float(risk_pct_in) if risk_pct_in is not None else None,
            fee_pct=float(fee_pct_in) if fee_pct_in is not None else None,
            slippage_pct=float(slippage_pct_in) if slippage_pct_in is not None else None,
            spread_pct=float(spread_pct_in) if spread_pct_in is not None else None,
            all_in_risk=bool(all_in_risk_in) if all_in_risk_in is not None else None,
        )

        state = RiskState.APPROVED if eval_res.is_approved else RiskState.REJECTED

        return RiskResult(
            risk_id=risk_id,
            engine_id=self.engine_id(),
            state=state,
            output=eval_res.model_dump(mode="json"),
            metadata={"engine": self.name(), "version": self.version()},
            validation={"rejection_reasons": list(eval_res.rejection_reasons)},
        )
