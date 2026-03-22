from __future__ import annotations

import asyncio
import logging
import time

from polymarket_copybot.clients.clob import ClobExecutor, ClobMarketClient
from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.domain.models import CopyDecision
from polymarket_copybot.repositories.sqlite_store import SQLiteStore

LOGGER = logging.getLogger(__name__)


class PriceCache:
    def __init__(self) -> None:
        self._prices: dict[str, float] = {}

    def set_price(self, asset: str, price: float) -> None:
        self._prices[asset] = price

    def get_price(self, asset: str) -> float | None:
        return self._prices.get(asset)

    def snapshot(self) -> dict[str, float]:
        return dict(self._prices)


class TakeProfitStopLossService:
    def __init__(
        self,
        config: AppConfig,
        store: SQLiteStore,
        price_cache: PriceCache,
        market_client: ClobMarketClient,
        executor: ClobExecutor,
    ) -> None:
        self.config = config
        self.store = store
        self.price_cache = price_cache
        self.market_client = market_client
        self.executor = executor

    async def run_forever(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                LOGGER.exception("Unhandled TP/SL error")
            await asyncio.sleep(max(1, self.config.poll_interval_seconds))

    async def tick(self) -> None:
        positions = self.store.list_open_positions()
        if not positions:
            return
        await self._refresh_missing_prices(positions)
        for row in positions:
            asset = str(row["asset"])
            if bool(row["non_tradeable"]):
                continue
            current_price = self.price_cache.get_price(asset)
            if current_price is None:
                continue
            self._update_position_state(row, current_price)
            refreshed = self.store.get_position(str(row["whale_wallet"]), asset)
            if refreshed is None:
                continue
            trigger_reason = self._should_exit(refreshed, current_price)
            if trigger_reason is None:
                continue
            await self._exit_position(refreshed, current_price, trigger_reason)

    async def _refresh_missing_prices(self, positions: list[object]) -> None:
        missing = [str(row["asset"]) for row in positions if self.price_cache.get_price(str(row["asset"])) is None]
        if not missing:
            return
        try:
            payload = await self.market_client.fetch_prices(missing, ["SELL"] * len(missing))
        except Exception:
            LOGGER.exception("Failed to refresh missing prices from CLOB")
            return
        for asset, sides in payload.items():
            price = sides.get("SELL") or sides.get("BUY")
            if price is not None and price > 0:
                self.price_cache.set_price(asset, price)

    def _update_position_state(self, row, current_price: float) -> None:
        whale_wallet = str(row["whale_wallet"])
        asset = str(row["asset"])
        entry_price = float(row["entry_price"] or 0)
        if entry_price <= 0:
            return
        tp_armed = bool(row["tp_armed"])
        peak_price = float(row["peak_price"]) if row["peak_price"] is not None else entry_price
        if current_price >= entry_price * (1 + self.config.take_profit_pct):
            tp_armed = True
            peak_price = max(peak_price, current_price)
        elif tp_armed:
            peak_price = max(peak_price, current_price)

        trailing_stop_price = peak_price * (1 - self.config.trailing_stop_pct) if tp_armed else None
        self.store.upsert_position(
            whale_wallet=whale_wallet,
            asset=asset,
            market_slug=row["market_slug"],
            title=row["title"],
            outcome=row["outcome"],
            net_size=float(row["net_size"]),
            net_usdc=float(row["net_usdc"]),
            entry_price=entry_price,
            last_price=current_price,
            tp_armed=tp_armed,
            peak_price=peak_price,
            stop_loss_price=entry_price * (1 - self.config.stop_loss_pct),
            take_profit_price=entry_price * (1 + self.config.take_profit_pct),
            trailing_stop_price=trailing_stop_price,
            realized_pnl=float(row["realized_pnl"] or 0),
            non_tradeable=bool(row["non_tradeable"]),
            settled=bool(row["settled"]),
            settlement_label=row["settlement_label"],
        )

    def _should_exit(self, row, current_price: float) -> str | None:
        if current_price <= 0:
            LOGGER.info("Skip TP/SL exit for %s: non-positive market price %.6f", row["asset"], current_price)
            return None
        stop_loss_price = row["stop_loss_price"]
        trailing_stop_price = row["trailing_stop_price"]
        if stop_loss_price is not None and current_price <= float(stop_loss_price):
            return "stop_loss"
        if bool(row["tp_armed"]) and trailing_stop_price is not None and current_price <= float(trailing_stop_price):
            return "trailing_stop"
        return None

    async def _exit_position(self, row, current_price: float, reason: str) -> None:
        whale_wallet = str(row["whale_wallet"])
        asset = str(row["asset"])
        requested_size = float(row["net_size"])
        requested_usdc = requested_size * current_price
        if requested_usdc <= 0:
            LOGGER.info(
                "Skip TP/SL SELL %s: requested_usdc is non-positive (size=%.6f price=%.6f)",
                asset,
                requested_size,
                current_price,
            )
            return
        decision = CopyDecision(
            whale_wallet=whale_wallet,
            tx_hash=f"{reason}:{asset}:{int(time.time())}",
            side="SELL",
            asset=asset,
            market_slug=row["market_slug"],
            title=f"TP/SL exit ({reason})",
            outcome=None,
            source_price=current_price,
            requested_size=requested_size,
            requested_usdc=requested_usdc,
            reason=reason,
        )
        report = await self.executor.execute(decision)
        if report.status not in {"filled", "dry_run"}:
            if report.error and "No orderbook exists" in report.error:
                LOGGER.info("Marking %s as non-tradeable after missing orderbook on SELL", asset)
                self.store.mark_position_non_tradeable(whale_wallet, asset, True)
            self.store.record_execution(
                whale_wallet=whale_wallet,
                tx_hash=decision.tx_hash,
                asset=asset,
                side="SELL",
                requested_size=requested_size,
                requested_usdc=requested_usdc,
                executed_size=report.executed_size,
                executed_price=report.executed_price,
                status=report.status,
                error=report.error,
                title=decision.title,
                outcome=decision.outcome,
            )
            return

        self.store.upsert_position(
            whale_wallet=whale_wallet,
            asset=asset,
            market_slug=row["market_slug"],
            title=row["title"],
            outcome=row["outcome"],
            net_size=0.0,
            net_usdc=0.0,
            entry_price=float(row["entry_price"] or 0),
            last_price=current_price,
            tp_armed=False,
            peak_price=float(row["peak_price"]) if row["peak_price"] is not None else current_price,
            stop_loss_price=float(row["stop_loss_price"]) if row["stop_loss_price"] is not None else None,
            take_profit_price=float(row["take_profit_price"]) if row["take_profit_price"] is not None else None,
            trailing_stop_price=None,
            realized_pnl=(
                float(row["realized_pnl"] or 0)
                + ((current_price - float(row["entry_price"] or 0)) * float(row["net_size"]))
            ),
            non_tradeable=False,
            settled=False,
            settlement_label=None,
        )
        self.store.record_execution(
            whale_wallet=whale_wallet,
            tx_hash=decision.tx_hash,
            asset=asset,
            side="SELL",
            requested_size=requested_size,
            requested_usdc=requested_usdc,
            executed_size=report.executed_size,
            executed_price=report.executed_price,
            status=report.status,
            error=report.error,
            title=decision.title,
            outcome=decision.outcome,
        )

    def handle_market_resolution(self, winning_asset: str) -> None:
        settled_rows = self.store.settle_winning_asset(winning_asset)
        market_slug = self.store.get_market_slug_for_asset(winning_asset)
        losing_rows = self.store.settle_losing_positions(market_slug, winning_asset) if market_slug else []
        if settled_rows:
            LOGGER.info("Settled %d dry/live tracked positions for winning asset %s", len(settled_rows), winning_asset)
        if losing_rows:
            LOGGER.info(
                "Settled %d tracked losing positions for market %s (winner %s)",
                len(losing_rows),
                market_slug,
                winning_asset,
            )
