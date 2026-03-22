from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import Message

from polymarket_copybot.clients.data_api import PolymarketDataAPI
from polymarket_copybot.clients.polygon_rpc import PolygonRPCClient
from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.repositories.sqlite_store import SQLiteStore
from polymarket_copybot.services.analytics import AnalyticsService

LOGGER = logging.getLogger(__name__)


def _is_allowed(config: AppConfig, user_id: int | None) -> bool:
    if user_id is None:
        return False
    if not config.telegram_allowed_user_ids:
        return True
    return user_id in config.telegram_allowed_user_ids


class TelegramControlBot:
    def __init__(
        self,
        config: AppConfig,
        store: SQLiteStore,
        analytics: AnalyticsService,
        data_api: PolymarketDataAPI,
        polygon_rpc: PolygonRPCClient,
    ) -> None:
        self.config = config
        self.store = store
        self.analytics = analytics
        self.data_api = data_api
        self.polygon_rpc = polygon_rpc
        self.router = Router()
        self._register_handlers()

    def _register_handlers(self) -> None:
        @self.router.message(Command("start", "help"))
        async def help_handler(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            await message.answer(
                "/status - balance and bot stats\n"
                "/start_copying - enable copying\n"
                "/stop_copying - disable copying\n"
                "/whales - show tracked wallets\n"
                "/addwhale <wallet> [nickname] - add whale\n"
                "/removewhale <wallet> - remove whale\n"
                "/stats - execution stats\n"
                "/balance - wallet balances"
            )

        @self.router.message(Command("start_copying"))
        async def start_copying(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            self.store.set_runtime_flag("copying_enabled", "1")
            await message.answer("Copy trading enabled.")

        @self.router.message(Command("stop_copying"))
        async def stop_copying(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            self.store.set_runtime_flag("copying_enabled", "0")
            await message.answer("Copy trading disabled.")

        @self.router.message(Command("whales"))
        async def whales(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            await message.answer(self.analytics.format_whales())

        @self.router.message(Command("addwhale"))
        async def add_whale(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            parts = (message.text or "").split(maxsplit=2)
            if len(parts) < 2:
                await message.answer("Usage: /addwhale <wallet> [nickname]")
                return
            wallet = parts[1].lower()
            nickname = parts[2] if len(parts) > 2 else None
            self.store.add_whale(wallet, nickname)
            await message.answer(f"Whale added: {wallet}")

        @self.router.message(Command("removewhale"))
        async def remove_whale(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                await message.answer("Usage: /removewhale <wallet>")
                return
            wallet = parts[1].lower()
            self.store.remove_whale(wallet)
            await message.answer(f"Whale removed: {wallet}")

        @self.router.message(Command("stats", "balance", "status"))
        async def status(message: Message) -> None:
            if not _is_allowed(self.config, message.from_user.id if message.from_user else None):
                return
            usdc = await self.polygon_rpc.get_usdc_balance(self.config.proxy_wallet)
            native = await self.polygon_rpc.get_native_balance(self.config.proxy_wallet)
            balance = await self.data_api.fetch_balance_snapshot(self.config.proxy_wallet, usdc, native)
            await message.answer(self.analytics.format_status_report(balance))

    async def run(self) -> None:
        if not self.config.telegram_bot_token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")
        bot = Bot(self.config.telegram_bot_token)
        dispatcher = Dispatcher()
        dispatcher.include_router(self.router)
        LOGGER.info("Starting Telegram bot")
        await dispatcher.start_polling(bot)
