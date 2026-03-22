from __future__ import annotations

import asyncio
import json

import httpx
import typer
import uvicorn
from dotenv import load_dotenv

from polymarket_copybot.bot.telegram_bot import TelegramControlBot
from polymarket_copybot.clients.clob import ClobExecutor, ClobMarketClient
from polymarket_copybot.clients.data_api import PolymarketDataAPI
from polymarket_copybot.clients.market_stream import MarketStreamClient
from polymarket_copybot.clients.polygon_rpc import PolygonRPCClient
from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.core.logging import configure_logging
from polymarket_copybot.repositories.sqlite_store import SQLiteStore
from polymarket_copybot.services.analytics import AnalyticsService
from polymarket_copybot.services.copier import CopyTradingService
from polymarket_copybot.services.risk import RiskManager
from polymarket_copybot.services.tpsl import PriceCache, TakeProfitStopLossService
from polymarket_copybot.web.app import create_web_app

app = typer.Typer(help="Polymarket whale copy trading bot")


def build_container() -> tuple[
    AppConfig,
    SQLiteStore,
    PolymarketDataAPI,
    PolygonRPCClient,
    AnalyticsService,
    CopyTradingService,
    TakeProfitStopLossService,
    MarketStreamClient,
    PriceCache,
    TelegramControlBot,
]:
    load_dotenv()
    config = AppConfig.from_env()
    config.ensure_runtime_dirs()
    configure_logging(config.log_level)

    store = SQLiteStore(config.database_path)
    store.initialize()

    data_api = PolymarketDataAPI(config.data_api_url)
    polygon_rpc = PolygonRPCClient(config.polygon_rpc_url, config.polygon_usdc_contract)
    analytics = AnalyticsService(store)
    risk_manager = RiskManager(config, store)
    executor = ClobExecutor(config)
    clob_market = ClobMarketClient(config.clob_url)
    price_cache = PriceCache()
    copier = CopyTradingService(config, store, data_api, polygon_rpc, risk_manager, executor)
    tpsl = TakeProfitStopLossService(config, store, price_cache, clob_market, executor)
    market_stream = MarketStreamClient()
    bot = TelegramControlBot(config, store, analytics, data_api, polygon_rpc)
    return config, store, data_api, polygon_rpc, analytics, copier, tpsl, market_stream, price_cache, bot


@app.command()
def init_db() -> None:
    load_dotenv()
    config = AppConfig.from_env()
    config.ensure_runtime_dirs()
    store = SQLiteStore(config.database_path)
    store.initialize()
    typer.echo(f"Database initialized at {config.database_path}")


@app.command()
def clear_state() -> None:
    load_dotenv()
    config = AppConfig.from_env()
    config.ensure_runtime_dirs()
    store = SQLiteStore(config.database_path)
    store.initialize()
    store.clear_trading_state()
    store.set_runtime_flag("copying_enabled", "0")
    typer.echo("Trading state cleared: positions, seen activities, execution log.")


@app.command()
def run_worker() -> None:
    _, _, _, _, _, copier, _, _, _, _ = build_container()
    asyncio.run(copier.run_forever())


@app.command()
def run_risk_worker() -> None:
    _, _, _, _, _, _, tpsl, _, _, _ = build_container()
    asyncio.run(tpsl.run_forever())


@app.command()
def run_bot() -> None:
    _, _, _, _, _, _, _, _, _, bot = build_container()
    asyncio.run(bot.run())


@app.command()
def check_balance(wallet: str | None = None) -> None:
    config, _, data_api, polygon_rpc, _, _, _, _, _, _ = build_container()
    target_wallet = wallet or config.proxy_wallet

    async def runner() -> None:
        usdc = await polygon_rpc.get_usdc_balance(target_wallet)
        native = await polygon_rpc.get_native_balance(target_wallet)
        snapshot = await data_api.fetch_balance_snapshot(target_wallet, usdc, native)
        typer.echo(f"Wallet: {snapshot.wallet}")
        typer.echo(f"USDC: {snapshot.usdc_balance:.4f}")
        typer.echo(f"Positions value: {snapshot.position_value:.4f}")
        typer.echo(f"POL/MATIC: {snapshot.native_balance:.4f}")
        typer.echo(f"Total equity: {snapshot.total_equity:.4f}")

    asyncio.run(runner())


@app.command()
def export_whale_trades(
    wallet: str,
    outfile: str = "whale_trades.json",
    page_size: int = 100,
    max_pages: int = 200,
) -> None:
    _, _, data_api, _, _, _, _, _, _, _ = build_container()

    async def runner() -> None:
        all_trades = []
        seen_keys: set[str] = set()
        offset = 0
        for _ in range(max_pages):
            try:
                page = await data_api.fetch_activity(wallet, limit=page_size, offset=offset)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 400:
                    typer.echo(
                        f"Stopped at offset {offset}: Data API rejected further pagination. "
                        f"Saving {len(all_trades)} collected trade rows."
                    )
                    break
                raise
            if not page:
                break
            for trade in page:
                dedupe = f"{trade.tx_hash}:{trade.asset}:{trade.side}:{trade.timestamp}"
                if dedupe in seen_keys:
                    continue
                seen_keys.add(dedupe)
                all_trades.append(
                    {
                        "whale_wallet": trade.whale_wallet,
                        "tx_hash": trade.tx_hash,
                        "timestamp": trade.timestamp,
                        "side": trade.side,
                        "asset": trade.asset,
                        "market_slug": trade.market_slug,
                        "title": trade.title,
                        "outcome": trade.outcome,
                        "price": trade.price,
                        "size": trade.size,
                        "usdc_size": trade.usdc_size,
                    }
                )
            offset += page_size
        with open(outfile, "w", encoding="utf-8") as fh:
            json.dump(all_trades, fh, ensure_ascii=False, indent=2)
        typer.echo(f"Exported {len(all_trades)} trade rows to {outfile}")

    asyncio.run(runner())


@app.command()
def run_web(host: str | None = None, port: int | None = None) -> None:
    config, store, data_api, polygon_rpc, analytics, _, _, _, price_cache, _ = build_container()
    web_app = create_web_app(config, store, analytics, data_api, polygon_rpc, price_cache)
    uvicorn.run(web_app, host=host or config.web_host, port=port or config.web_port)


@app.command()
def run_all() -> None:
    config, store, data_api, polygon_rpc, analytics, copier, tpsl, market_stream, price_cache, bot = build_container()

    def asset_supplier() -> list[str]:
        return [str(row["asset"]) for row in store.list_open_positions()]

    def on_price(asset: str, price: float) -> None:
        tpsl.price_cache.set_price(asset, price)

    def on_resolution(winning_asset: str) -> None:
        tpsl.handle_market_resolution(winning_asset)

    web_app = create_web_app(config, store, analytics, data_api, polygon_rpc, price_cache)

    async def runner() -> None:
        await asyncio.gather(
            copier.run_forever(),
            tpsl.run_forever(),
            market_stream.run(asset_supplier=asset_supplier, on_price=on_price, on_resolution=on_resolution),
            bot.run(),
            uvicorn.Server(
                uvicorn.Config(web_app, host=config.web_host, port=config.web_port, log_level="info")
            ).serve(),
        )

    asyncio.run(runner())


if __name__ == "__main__":
    app()
