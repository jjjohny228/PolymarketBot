from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal


TradeSide = Literal["BUY", "SELL"]
ExecutionStatus = Literal["pending", "dry_run", "filled", "skipped", "failed"]


@dataclass(slots=True)
class WhaleAccount:
    wallet: str
    nickname: str | None = None
    enabled: bool = True
    created_at: datetime | None = None


@dataclass(slots=True)
class TradeActivity:
    whale_wallet: str
    tx_hash: str
    timestamp: int
    side: TradeSide
    asset: str
    market_slug: str | None
    title: str | None
    outcome: str | None
    price: float
    size: float
    usdc_size: float


@dataclass(slots=True)
class BalanceSnapshot:
    wallet: str
    usdc_balance: float
    position_value: float
    native_balance: float

    @property
    def total_equity(self) -> float:
        return self.usdc_balance + self.position_value


@dataclass(slots=True)
class CopyDecision:
    whale_wallet: str
    tx_hash: str
    side: TradeSide
    asset: str
    market_slug: str | None
    title: str | None
    outcome: str | None
    source_price: float
    requested_size: float
    requested_usdc: float
    reason: str


@dataclass(slots=True)
class ExecutionReport:
    whale_wallet: str
    tx_hash: str
    side: TradeSide
    asset: str
    requested_size: float
    requested_usdc: float
    executed_size: float
    executed_price: float | None
    status: ExecutionStatus
    error: str | None = None


@dataclass(slots=True)
class ManagedPosition:
    whale_wallet: str
    asset: str
    net_size: float
    net_usdc: float
    entry_price: float | None
    last_price: float | None
    tp_armed: bool
    peak_price: float | None
    stop_loss_price: float | None
    take_profit_price: float | None
    trailing_stop_price: float | None
