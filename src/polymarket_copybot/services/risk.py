from __future__ import annotations

import logging

from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.domain.models import BalanceSnapshot, CopyDecision, TradeActivity
from polymarket_copybot.repositories.sqlite_store import SQLiteStore

LOGGER = logging.getLogger(__name__)


class RiskManager:
    def __init__(self, config: AppConfig, store: SQLiteStore) -> None:
        self.config = config
        self.store = store

    def build_decision(
        self,
        activity: TradeActivity,
        follower_balance: BalanceSnapshot,
        whale_balance: BalanceSnapshot,
    ) -> CopyDecision | None:
        if follower_balance.usdc_balance <= self.config.min_usdc_reserve and activity.side == "BUY":
            LOGGER.info(
                "Skip BUY %s: follower balance %.4f is at/below reserve %.4f",
                activity.asset,
                follower_balance.usdc_balance,
                self.config.min_usdc_reserve,
            )
            return None

        if activity.side == "BUY":
            if self.store.count_open_positions_for_asset(activity.asset) >= self.config.max_open_trades_per_asset:
                LOGGER.info("Skip BUY %s: max open trades per asset reached", activity.asset)
                return None
            available = max(0.0, follower_balance.usdc_balance - self.config.min_usdc_reserve)
            requested_usdc, reason = self._buy_notional(activity, follower_balance, whale_balance, available)
            requested_usdc = min(requested_usdc, available, self.config.max_copy_trade_usdc)
            if requested_usdc < self.config.min_copy_trade_usdc:
                LOGGER.info(
                    "Skip BUY %s: requested_usdc %.6f below min_copy_trade_usdc %.6f",
                    activity.asset,
                    requested_usdc,
                    self.config.min_copy_trade_usdc,
                )
                return None
            if not self.config.dry_run and requested_usdc < self.config.min_live_buy_usdc:
                LOGGER.info(
                    "Skip BUY %s: requested_usdc %.6f below exchange min live buy %.6f",
                    activity.asset,
                    requested_usdc,
                    self.config.min_live_buy_usdc,
                )
                return None
            requested_size = requested_usdc / max(activity.price, 0.01)
            return CopyDecision(
                whale_wallet=activity.whale_wallet,
                tx_hash=activity.tx_hash,
                side=activity.side,
                asset=activity.asset,
                market_slug=activity.market_slug,
                title=activity.title,
                outcome=activity.outcome,
                source_price=activity.price,
                requested_size=requested_size,
                requested_usdc=requested_usdc,
                reason=reason,
            )

        existing = self.store.get_position(activity.whale_wallet, activity.asset)
        if existing is None or float(existing["net_size"]) <= 0:
            LOGGER.info("Skip SELL %s: no mirrored open position for whale %s", activity.asset, activity.whale_wallet)
            return None
        current_size = float(existing["net_size"])
        current_usdc = float(existing["net_usdc"])
        sell_ratio = min(1.0, activity.usdc_size / max(current_usdc, 1e-9))
        requested_size = current_size * sell_ratio
        requested_usdc = min(current_usdc, requested_size * max(activity.price, 0.01))
        if requested_usdc < self.config.min_copy_trade_usdc:
            LOGGER.info(
                "Skip SELL %s: requested_usdc %.6f below min_copy_trade_usdc %.6f",
                activity.asset,
                requested_usdc,
                self.config.min_copy_trade_usdc,
            )
            return None
        return CopyDecision(
            whale_wallet=activity.whale_wallet,
            tx_hash=activity.tx_hash,
            side="SELL",
            asset=activity.asset,
            market_slug=activity.market_slug,
            title=activity.title,
            outcome=activity.outcome,
            source_price=activity.price,
            requested_size=requested_size,
            requested_usdc=requested_usdc,
            reason="strict_mirrored_sell" if self.config.copy_mode == "strict_mirrored" else "copy_sell",
        )

    def apply_execution(self, decision: CopyDecision, executed_size: float, executed_price: float | None) -> None:
        position = self.store.get_position(decision.whale_wallet, decision.asset)
        old_size = float(position["net_size"]) if position else 0.0
        old_usdc = float(position["net_usdc"]) if position else 0.0
        old_entry = float(position["entry_price"]) if position and position["entry_price"] is not None else None
        realized_pnl = float(position["realized_pnl"]) if position and position["realized_pnl"] is not None else 0.0

        if decision.side == "BUY":
            new_size = old_size + executed_size
            new_usdc = old_usdc + decision.requested_usdc
            entry_price = new_usdc / max(new_size, 1e-9)
            tp_armed = False
            peak_price = executed_price or decision.source_price
            stop_loss_price = entry_price * (1 - self.config.stop_loss_pct)
            take_profit_price = entry_price * (1 + self.config.take_profit_pct)
            trailing_stop_price = None
            if self.config.dry_run:
                self._apply_paper_cash_delta(-decision.requested_usdc)
        else:
            new_size = max(0.0, old_size - executed_size)
            new_usdc = max(0.0, old_usdc - decision.requested_usdc)
            entry_price = old_entry
            if old_entry is not None and executed_price is not None:
                realized_pnl += (executed_price - old_entry) * executed_size
            if self.config.dry_run:
                fill_price = executed_price if executed_price is not None else decision.source_price
                self._apply_paper_cash_delta(executed_size * fill_price)
            tp_armed = bool(position["tp_armed"]) if position else False
            peak_price = float(position["peak_price"]) if position and position["peak_price"] is not None else executed_price
            stop_loss_price = float(position["stop_loss_price"]) if position and position["stop_loss_price"] is not None else None
            take_profit_price = float(position["take_profit_price"]) if position and position["take_profit_price"] is not None else None
            trailing_stop_price = (
                float(position["trailing_stop_price"])
                if position and position["trailing_stop_price"] is not None
                else None
            )
        self.store.upsert_position(
            whale_wallet=decision.whale_wallet,
            asset=decision.asset,
            market_slug=decision.market_slug if decision.market_slug is not None else (position["market_slug"] if position else None),
            title=decision.title if decision.title is not None else (position["title"] if position else None),
            outcome=decision.outcome if decision.outcome is not None else (position["outcome"] if position else None),
            net_size=new_size,
            net_usdc=new_usdc,
            entry_price=entry_price,
            last_price=executed_price,
            tp_armed=tp_armed if new_size > 0 else False,
            peak_price=peak_price if new_size > 0 else None,
            stop_loss_price=stop_loss_price if new_size > 0 else None,
            take_profit_price=take_profit_price if new_size > 0 else None,
            trailing_stop_price=trailing_stop_price if new_size > 0 else None,
            realized_pnl=realized_pnl,
            non_tradeable=bool(position["non_tradeable"]) if position and position["non_tradeable"] is not None else False,
            settled=bool(position["settled"]) if position and position["settled"] is not None else False,
            settlement_label=position["settlement_label"] if position else None,
        )

    def _sizing_ratio(self, follower_equity: float, whale_equity: float) -> float:
        whale_equity = max(whale_equity, 1.0)
        ratio = (follower_equity / whale_equity) * self.config.trade_multiplier
        return max(0.0, ratio)

    def _buy_notional(
        self,
        activity: TradeActivity,
        follower_balance: BalanceSnapshot,
        whale_balance: BalanceSnapshot,
        available: float,
    ) -> tuple[float, str]:
        if self.config.copy_mode == "exact_notional":
            return min(activity.usdc_size, available), "exact_notional_buy"
        ratio = self._sizing_ratio(follower_balance.total_equity, whale_balance.total_equity)
        return activity.usdc_size * ratio, "proportional_buy"

    def _apply_paper_cash_delta(self, delta: float) -> None:
        current = self.store.get_runtime_float("paper_cash_balance")
        if current is None:
            current = self.config.dry_run_starting_balance
        self.store.set_runtime_float("paper_cash_balance", max(0.0, current + delta))
