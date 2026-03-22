from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.domain.models import CopyDecision, ExecutionReport

LOGGER = logging.getLogger(__name__)


class ClobExecutor:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._client = None

    def _build_client(self):
        if self._client is not None:
            return self._client
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import ApiCreds

        client = ClobClient(
            host=self.config.clob_url,
            chain_id=self.config.chain_id,
            key=self.config.private_key,
            signature_type=self.config.signature_type,
            funder=self.config.funder or self.config.proxy_wallet,
        )
        if self.config.api_key and self.config.api_secret and self.config.api_passphrase:
            client.set_api_creds(
                ApiCreds(
                    api_key=self.config.api_key,
                    api_secret=self.config.api_secret,
                    api_passphrase=self.config.api_passphrase,
                )
            )
        else:
            client.set_api_creds(client.create_or_derive_api_creds())
        self._client = client
        return client

    async def execute(self, decision: CopyDecision) -> ExecutionReport:
        if self.config.dry_run:
            LOGGER.info("Dry run copy trade %s %s %.4f", decision.side, decision.asset, decision.requested_size)
            return ExecutionReport(
                whale_wallet=decision.whale_wallet,
                tx_hash=decision.tx_hash,
                side=decision.side,
                asset=decision.asset,
                requested_size=decision.requested_size,
                requested_usdc=decision.requested_usdc,
                executed_size=decision.requested_size,
                executed_price=decision.source_price,
                status="dry_run",
            )

        try:
            return await asyncio.to_thread(self._execute_sync, decision)
        except Exception as exc:
            LOGGER.exception(
                "Order execution failed for %s %s requested_usdc=%.6f requested_size=%.6f",
                decision.side,
                decision.asset,
                decision.requested_usdc,
                decision.requested_size,
            )
            return ExecutionReport(
                whale_wallet=decision.whale_wallet,
                tx_hash=decision.tx_hash,
                side=decision.side,
                asset=decision.asset,
                requested_size=decision.requested_size,
                requested_usdc=decision.requested_usdc,
                executed_size=0.0,
                executed_price=None,
                status="failed",
                error=str(exc),
            )

    def _execute_sync(self, decision: CopyDecision) -> ExecutionReport:
        from py_clob_client.clob_types import MarketOrderArgs, OrderType
        from py_clob_client.order_builder.constants import BUY, SELL

        client = self._build_client()
        side = BUY if decision.side == "BUY" else SELL
        market_order = MarketOrderArgs(
            token_id=decision.asset,
            amount=decision.requested_usdc,
            side=side,
            order_type=OrderType.FOK,
        )
        signed = client.create_market_order(market_order)
        response = client.post_order(signed, OrderType.FOK)
        price = None
        if isinstance(response, dict):
            price = response.get("price")
        return ExecutionReport(
            whale_wallet=decision.whale_wallet,
            tx_hash=decision.tx_hash,
            side=decision.side,
            asset=decision.asset,
            requested_size=decision.requested_size,
            requested_usdc=decision.requested_usdc,
            executed_size=decision.requested_size,
            executed_price=float(price) if price is not None else decision.source_price,
            status="filled",
        )


class ClobMarketClient:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def fetch_prices(self, asset_ids: list[str], sides: list[str]) -> dict[str, dict[str, float]]:
        if not asset_ids:
            return {}
        requests = [
            {"token_id": asset_id, "side": side}
            for asset_id, side in zip(asset_ids, sides, strict=False)
            if asset_id and side
        ]
        if not requests:
            return {}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/prices",
                json=requests,
            )
            response.raise_for_status()
        payload: dict[str, Any] = response.json()
        normalized: dict[str, dict[str, float]] = {}
        for asset_id, side_map in payload.items():
            normalized[asset_id] = {
                side: float(price)
                for side, price in side_map.items()
            }
        return normalized
