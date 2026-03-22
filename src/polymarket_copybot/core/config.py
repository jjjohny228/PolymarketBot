from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _read_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _read_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(slots=True)
class AppConfig:
    app_env: str
    log_level: str
    proxy_wallet: str
    funder: str
    private_key: str
    api_key: str
    api_secret: str
    api_passphrase: str
    signature_type: int
    chain_id: int
    clob_url: str
    data_api_url: str
    gamma_api_url: str
    polygon_rpc_url: str
    polygon_usdc_contract: str
    database_path: Path
    poll_interval_seconds: int
    copy_mode: str
    trade_multiplier: float
    min_copy_trade_usdc: float
    max_copy_trade_usdc: float
    min_live_buy_usdc: float
    max_slippage_bps: int
    max_open_trades_per_asset: int
    min_usdc_reserve: float
    stop_loss_pct: float
    take_profit_pct: float
    trailing_stop_pct: float
    dry_run_starting_balance: float
    dry_run: bool
    telegram_bot_token: str
    telegram_allowed_user_ids: list[int]
    web_enabled: bool
    web_host: str
    web_port: int
    web_auth_disabled: bool
    web_admin_password: str
    web_admin_api_key: str
    web_session_secret: str
    web_allowed_hosts: list[str]

    @classmethod
    def from_env(cls) -> "AppConfig":
        db_path = Path(os.getenv("DATABASE_PATH", "./data/copybot.sqlite3")).expanduser()
        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            proxy_wallet=os.getenv("POLYMARKET_PROXY_WALLET", ""),
            funder=os.getenv("POLYMARKET_FUNDER", ""),
            private_key=os.getenv("POLYMARKET_PRIVATE_KEY", ""),
            api_key=os.getenv("POLYMARKET_API_KEY", ""),
            api_secret=os.getenv("POLYMARKET_API_SECRET", ""),
            api_passphrase=os.getenv("POLYMARKET_API_PASSPHRASE", ""),
            signature_type=int(os.getenv("POLYMARKET_SIGNATURE_TYPE", "1")),
            chain_id=int(os.getenv("POLYMARKET_CHAIN_ID", "137")),
            clob_url=os.getenv("POLYMARKET_CLOB_URL", "https://clob.polymarket.com"),
            data_api_url=os.getenv("POLYMARKET_DATA_API_URL", "https://data-api.polymarket.com"),
            gamma_api_url=os.getenv("POLYMARKET_GAMMA_API_URL", "https://gamma-api.polymarket.com"),
            polygon_rpc_url=os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com"),
            polygon_usdc_contract=os.getenv(
                "POLYGON_USDC_CONTRACT",
                "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",
            ),
            database_path=db_path,
            poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "3")),
            copy_mode=os.getenv("COPY_MODE", "strict_mirrored"),
            trade_multiplier=float(os.getenv("TRADE_MULTIPLIER", "1.0")),
            min_copy_trade_usdc=float(os.getenv("MIN_COPY_TRADE_USDC", "5")),
            max_copy_trade_usdc=float(os.getenv("MAX_COPY_TRADE_USDC", "100")),
            min_live_buy_usdc=float(os.getenv("MIN_LIVE_BUY_USDC", "1")),
            max_slippage_bps=int(os.getenv("MAX_SLIPPAGE_BPS", "250")),
            max_open_trades_per_asset=int(os.getenv("MAX_OPEN_TRADES_PER_ASSET", "3")),
            min_usdc_reserve=float(os.getenv("MIN_USDC_RESERVE", "25")),
            stop_loss_pct=float(os.getenv("STOP_LOSS_PCT", "0.12")),
            take_profit_pct=float(os.getenv("TAKE_PROFIT_PCT", "0.15")),
            trailing_stop_pct=float(os.getenv("TRAILING_STOP_PCT", "0.08")),
            dry_run_starting_balance=float(os.getenv("DRY_RUN_STARTING_BALANCE", "0")),
            dry_run=_read_bool(os.getenv("DRY_RUN"), True),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_allowed_user_ids=[
                int(item) for item in _read_list(os.getenv("TELEGRAM_ALLOWED_USER_IDS"))
            ],
            web_enabled=_read_bool(os.getenv("WEB_ENABLED"), True),
            web_host=os.getenv("WEB_HOST", "127.0.0.1"),
            web_port=int(os.getenv("WEB_PORT", "8000")),
            web_auth_disabled=_read_bool(os.getenv("WEB_AUTH_DISABLED"), False),
            web_admin_password=os.getenv("WEB_ADMIN_PASSWORD", ""),
            web_admin_api_key=os.getenv("WEB_ADMIN_API_KEY", ""),
            web_session_secret=os.getenv("WEB_SESSION_SECRET", ""),
            web_allowed_hosts=_read_list(os.getenv("WEB_ALLOWED_HOSTS")) or ["127.0.0.1", "localhost"],
        )

    def ensure_runtime_dirs(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
