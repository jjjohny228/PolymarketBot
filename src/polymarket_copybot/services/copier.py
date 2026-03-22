from __future__ import annotations

import asyncio
import logging

from polymarket_copybot.clients.clob import ClobExecutor
from polymarket_copybot.clients.data_api import PolymarketDataAPI
from polymarket_copybot.clients.polygon_rpc import PolygonRPCClient
from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.domain.models import BalanceSnapshot, TradeActivity
from polymarket_copybot.repositories.sqlite_store import SQLiteStore
from polymarket_copybot.services.risk import RiskManager

LOGGER = logging.getLogger(__name__)


class CopyTradingService:
    def __init__(
        self,
        config: AppConfig,
        store: SQLiteStore,
        data_api: PolymarketDataAPI,
        polygon_rpc: PolygonRPCClient,
        risk_manager: RiskManager,
        executor: ClobExecutor,
    ) -> None:
        self.config = config
        self.store = store
        self.data_api = data_api
        self.polygon_rpc = polygon_rpc
        self.risk_manager = risk_manager
        self.executor = executor

    async def run_forever(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                LOGGER.exception("Unhandled error in copy trading tick")
            await asyncio.sleep(self.config.poll_interval_seconds)

    async def tick(self) -> None:
        if self.store.get_runtime_flag("copying_enabled") != "1":
            return
        whales = self.store.list_enabled_whales()
        if not whales:
            return
        if self.store.get_runtime_flag("bootstrap_completed") != "1":
            await self._bootstrap_recent_trades(whales)
            self.store.set_runtime_flag("bootstrap_completed", "1")
            LOGGER.info("Bootstrap completed: recent whale trades parsed and stored without execution")
            return

        follower_balance = await self._fetch_wallet_balance(self.config.proxy_wallet)
        for whale_row in whales:
            whale_wallet = str(whale_row["wallet"])
            whale_balance = await self._fetch_wallet_balance(whale_wallet)
            activities = await self.data_api.fetch_activity(whale_wallet, limit=30)
            ordered = sorted(activities, key=lambda item: item.timestamp)
            for activity in ordered:
                if not self._should_handle(activity):
                    continue
                decision = self.risk_manager.build_decision(activity, follower_balance, whale_balance)
                if decision is None:
                    continue
                LOGGER.info(
                    "Copy decision %s %s requested_usdc=%.6f requested_size=%.6f whale=%s reason=%s",
                    decision.side,
                    decision.asset,
                    decision.requested_usdc,
                    decision.requested_size,
                    decision.whale_wallet,
                    decision.reason,
                )
                report = await self.executor.execute(decision)
                if report.status in {"filled", "dry_run"}:
                    self.risk_manager.apply_execution(
                        decision,
                        executed_size=report.executed_size,
                        executed_price=report.executed_price,
                    )
                self.store.record_execution(
                    whale_wallet=decision.whale_wallet,
                    tx_hash=decision.tx_hash,
                    asset=decision.asset,
                    side=decision.side,
                    requested_size=decision.requested_size,
                    requested_usdc=decision.requested_usdc,
                    executed_size=report.executed_size,
                    executed_price=report.executed_price,
                    status=report.status,
                    error=report.error,
                    title=decision.title,
                    outcome=decision.outcome,
                )

    async def _bootstrap_recent_trades(self, whales: list[object]) -> None:
        for whale_row in whales:
            whale_wallet = str(whale_row["wallet"])
            activities = await self.data_api.fetch_activity(whale_wallet, limit=30)
            for activity in activities:
                dedupe_key = f"{activity.tx_hash}:{activity.asset}:{activity.side}:{activity.timestamp}"
                self.store.store_parsed_trade(
                    dedupe_key=dedupe_key,
                    whale_wallet=activity.whale_wallet,
                    tx_hash=activity.tx_hash,
                    asset=activity.asset,
                    side=activity.side,
                    timestamp=activity.timestamp,
                    market_slug=activity.market_slug,
                    title=activity.title,
                    outcome=activity.outcome,
                    price=activity.price,
                    size=activity.size,
                    usdc_size=activity.usdc_size,
                )
                self.store.record_activity_if_new(
                    dedupe_key=dedupe_key,
                    whale_wallet=activity.whale_wallet,
                    tx_hash=activity.tx_hash,
                    asset=activity.asset,
                    side=activity.side,
                    timestamp=activity.timestamp,
                )

    def _should_handle(self, activity: TradeActivity) -> bool:
        dedupe_key = f"{activity.tx_hash}:{activity.asset}:{activity.side}:{activity.timestamp}"
        return self.store.record_activity_if_new(
            dedupe_key=dedupe_key,
            whale_wallet=activity.whale_wallet,
            tx_hash=activity.tx_hash,
            asset=activity.asset,
            side=activity.side,
            timestamp=activity.timestamp,
        )

    async def _fetch_wallet_balance(self, wallet: str) -> BalanceSnapshot:
        native_balance = await self.polygon_rpc.get_native_balance(wallet)
        if (
            self.config.dry_run
            and self.config.dry_run_starting_balance > 0
            and wallet.lower() == self.config.proxy_wallet.lower()
        ):
            paper_cash = self.store.get_runtime_float("paper_cash_balance")
            if paper_cash is None:
                paper_cash = self.config.dry_run_starting_balance
                self.store.set_runtime_float("paper_cash_balance", paper_cash)
            paper_stats = self.store.get_paper_pnl_stats()
            return BalanceSnapshot(
                wallet=wallet.lower(),
                usdc_balance=paper_cash,
                position_value=float(paper_stats["marked_value"]),
                native_balance=native_balance,
            )

        usdc_balance = await self.polygon_rpc.get_usdc_balance(wallet)
        return await self.data_api.fetch_balance_snapshot(wallet, usdc_balance, native_balance)
