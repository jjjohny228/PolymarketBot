from __future__ import annotations

import asyncio
import json
import logging
import ssl
from collections.abc import Callable

import certifi
import websockets

LOGGER = logging.getLogger(__name__)


class MarketStreamClient:
    def __init__(
        self,
        endpoint: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market",
        heartbeat_seconds: int = 10,
    ) -> None:
        self.endpoint = endpoint
        self.heartbeat_seconds = heartbeat_seconds
        self.ssl_context = ssl.create_default_context(cafile=certifi.where())

    async def run(
        self,
        asset_supplier: Callable[[], list[str]],
        on_price: Callable[[str, float], None],
        on_resolution: Callable[[str], None] | None = None,
    ) -> None:
        while True:
            assets = [asset for asset in asset_supplier() if asset]
            if not assets:
                await asyncio.sleep(3)
                continue
            try:
                await self._run_session(assets, on_price, on_resolution)
            except Exception:
                LOGGER.exception("Market websocket disconnected, reconnecting")
                await asyncio.sleep(3)

    async def _run_session(
        self,
        assets: list[str],
        on_price: Callable[[str, float], None],
        on_resolution: Callable[[str], None] | None,
    ) -> None:
        async with websockets.connect(
            self.endpoint,
            ping_interval=None,
            ssl=self.ssl_context,
        ) as websocket:
            await websocket.send(
                json.dumps(
                    {
                        "assets_ids": assets,
                        "type": "market",
                        "custom_feature_enabled": True,
                    }
                )
            )
            heartbeat = asyncio.create_task(self._heartbeat(websocket))
            try:
                while True:
                    raw = await websocket.recv()
                    if raw == "PONG":
                        continue
                    payload = json.loads(raw)
                    events = payload if isinstance(payload, list) else [payload]
                    for data in events:
                        if not isinstance(data, dict):
                            LOGGER.debug("Skipping unexpected websocket payload item: %r", data)
                            continue
                        event_type = data.get("event_type")
                        if event_type == "best_bid_ask":
                            price = data.get("best_bid") or data.get("best_ask")
                            asset_id = data.get("asset_id")
                            if price and asset_id:
                                on_price(str(asset_id), float(price))
                        elif event_type == "last_trade_price":
                            price = data.get("price")
                            asset_id = data.get("asset_id")
                            if price and asset_id:
                                on_price(str(asset_id), float(price))
                        elif event_type == "market_resolved" and on_resolution is not None:
                            winning_asset = data.get("winning_asset_id")
                            if winning_asset:
                                on_resolution(str(winning_asset))
            finally:
                heartbeat.cancel()

    async def _heartbeat(self, websocket: websockets.ClientConnection) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            await websocket.send("PING")
