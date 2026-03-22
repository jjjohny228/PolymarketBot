from __future__ import annotations

import httpx

from polymarket_copybot.domain.models import BalanceSnapshot, TradeActivity


class PolymarketDataAPI:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def fetch_activity(self, wallet: str, limit: int = 100, offset: int = 0) -> list[TradeActivity]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                f"{self.base_url}/activity",
                params={"user": wallet, "limit": limit, "offset": offset},
            )
            response.raise_for_status()
        payload = response.json()
        trades: list[TradeActivity] = []
        for item in payload:
            if item.get("type") != "TRADE":
                continue
            tx_hash = item.get("transactionHash")
            asset = item.get("asset")
            side = item.get("side")
            if not tx_hash or not asset or side not in {"BUY", "SELL"}:
                continue
            trades.append(
                TradeActivity(
                    whale_wallet=wallet.lower(),
                    tx_hash=tx_hash,
                    timestamp=int(item.get("timestamp") or 0),
                    side=side,
                    asset=asset,
                    market_slug=item.get("slug"),
                    title=item.get("title"),
                    outcome=item.get("outcome"),
                    price=float(item.get("price") or 0),
                    size=float(item.get("size") or 0),
                    usdc_size=float(item.get("usdcSize") or 0),
                )
            )
        return trades

    async def fetch_position_value(self, wallet: str) -> float:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(f"{self.base_url}/value", params={"user": wallet})
            response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list) and payload:
            return float(payload[0].get("value") or 0)
        if isinstance(payload, dict):
            return float(payload.get("value") or 0)
        return 0.0

    async def fetch_balance_snapshot(
        self,
        wallet: str,
        usdc_balance: float,
        native_balance: float,
    ) -> BalanceSnapshot:
        position_value = await self.fetch_position_value(wallet)
        return BalanceSnapshot(
            wallet=wallet.lower(),
            usdc_balance=usdc_balance,
            position_value=position_value,
            native_balance=native_balance,
        )
