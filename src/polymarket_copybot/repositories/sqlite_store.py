from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


class SQLiteStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS whales (
                    wallet TEXT PRIMARY KEY,
                    nickname TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS runtime_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS seen_activities (
                    dedupe_key TEXT PRIMARY KEY,
                    whale_wallet TEXT NOT NULL,
                    tx_hash TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    side TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS parsed_trades (
                    dedupe_key TEXT PRIMARY KEY,
                    whale_wallet TEXT NOT NULL,
                    tx_hash TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    side TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    market_slug TEXT,
                    title TEXT,
                    outcome TEXT,
                    price REAL NOT NULL,
                    size REAL NOT NULL,
                    usdc_size REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS copied_positions (
                    whale_wallet TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    market_slug TEXT,
                    title TEXT,
                    outcome TEXT,
                    net_size REAL NOT NULL DEFAULT 0,
                    net_usdc REAL NOT NULL DEFAULT 0,
                    entry_price REAL,
                    last_price REAL,
                    tp_armed INTEGER NOT NULL DEFAULT 0,
                    peak_price REAL,
                    stop_loss_price REAL,
                    take_profit_price REAL,
                    trailing_stop_price REAL,
                    realized_pnl REAL NOT NULL DEFAULT 0,
                    non_tradeable INTEGER NOT NULL DEFAULT 0,
                    settled INTEGER NOT NULL DEFAULT 0,
                    settlement_label TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (whale_wallet, asset)
                );

                CREATE TABLE IF NOT EXISTS execution_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    whale_wallet TEXT NOT NULL,
                    tx_hash TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    side TEXT NOT NULL,
                    requested_size REAL NOT NULL,
                    requested_usdc REAL NOT NULL,
                    executed_size REAL NOT NULL,
                    executed_price REAL,
                    status TEXT NOT NULL,
                    error TEXT,
                    title TEXT,
                    outcome TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._ensure_column(conn, "copied_positions", "entry_price", "REAL")
            self._ensure_column(conn, "copied_positions", "market_slug", "TEXT")
            self._ensure_column(conn, "copied_positions", "title", "TEXT")
            self._ensure_column(conn, "copied_positions", "outcome", "TEXT")
            self._ensure_column(conn, "copied_positions", "tp_armed", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "copied_positions", "peak_price", "REAL")
            self._ensure_column(conn, "copied_positions", "stop_loss_price", "REAL")
            self._ensure_column(conn, "copied_positions", "take_profit_price", "REAL")
            self._ensure_column(conn, "copied_positions", "trailing_stop_price", "REAL")
            self._ensure_column(conn, "copied_positions", "realized_pnl", "REAL NOT NULL DEFAULT 0")
            self._ensure_column(conn, "copied_positions", "non_tradeable", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "copied_positions", "settled", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "copied_positions", "settlement_label", "TEXT")
            if self.get_runtime_flag("copying_enabled") is None:
                self.set_runtime_flag("copying_enabled", "0")

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        if any(row["name"] == column for row in rows):
            return
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def get_runtime_flag(self, key: str) -> str | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = ?",
                (key,),
            ).fetchone()
            return None if row is None else str(row["value"])

    def set_runtime_flag(self, key: str, value: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO runtime_state(key, value, updated_at)
                VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_runtime_float(self, key: str) -> float | None:
        value = self.get_runtime_flag(key)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    def set_runtime_float(self, key: str, value: float) -> None:
        self.set_runtime_flag(key, f"{value:.10f}")

    def add_whale(self, wallet: str, nickname: str | None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO whales(wallet, nickname, enabled, created_at)
                VALUES(?, ?, 1, ?)
                ON CONFLICT(wallet) DO UPDATE SET
                    nickname = COALESCE(excluded.nickname, whales.nickname),
                    enabled = 1
                """,
                (wallet.lower(), nickname, now),
            )

    def remove_whale(self, wallet: str) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM whales WHERE wallet = ?", (wallet.lower(),))

    def list_whales(self) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT wallet, nickname, enabled, created_at FROM whales ORDER BY created_at ASC"
            ).fetchall()
            return list(rows)

    def list_enabled_whales(self) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT wallet, nickname, enabled, created_at
                FROM whales
                WHERE enabled = 1
                ORDER BY created_at ASC
                """
            ).fetchall()
            return list(rows)

    def record_activity_if_new(
        self,
        dedupe_key: str,
        whale_wallet: str,
        tx_hash: str,
        asset: str,
        side: str,
        timestamp: int,
    ) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO seen_activities(
                        dedupe_key, whale_wallet, tx_hash, asset, side, timestamp, created_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (dedupe_key, whale_wallet.lower(), tx_hash, asset, side, timestamp, now),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def store_parsed_trade(
        self,
        dedupe_key: str,
        whale_wallet: str,
        tx_hash: str,
        asset: str,
        side: str,
        timestamp: int,
        market_slug: str | None,
        title: str | None,
        outcome: str | None,
        price: float,
        size: float,
        usdc_size: float,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO parsed_trades(
                    dedupe_key, whale_wallet, tx_hash, asset, side, timestamp, market_slug,
                    title, outcome, price, size, usdc_size, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dedupe_key,
                    whale_wallet.lower(),
                    tx_hash,
                    asset,
                    side,
                    timestamp,
                    market_slug,
                    title,
                    outcome,
                    price,
                    size,
                    usdc_size,
                    now,
                ),
            )

    def get_market_slug_for_asset(self, asset: str) -> str | None:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT market_slug
                FROM copied_positions
                WHERE asset = ? AND market_slug IS NOT NULL
                UNION ALL
                SELECT market_slug
                FROM parsed_trades
                WHERE asset = ? AND market_slug IS NOT NULL
                LIMIT 1
                """,
                (asset, asset),
            ).fetchone()
            return None if row is None else row["market_slug"]

    def get_position(self, whale_wallet: str, asset: str) -> sqlite3.Row | None:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price, last_price, tp_armed,
                       peak_price, stop_loss_price, take_profit_price, trailing_stop_price,
                       realized_pnl, non_tradeable, settled, settlement_label, updated_at
                FROM copied_positions
                WHERE whale_wallet = ? AND asset = ?
                """,
                (whale_wallet.lower(), asset),
            ).fetchone()
            return row

    def upsert_position(
        self,
        whale_wallet: str,
        asset: str,
        market_slug: str | None,
        title: str | None,
        outcome: str | None,
        net_size: float,
        net_usdc: float,
        entry_price: float | None,
        last_price: float | None,
        tp_armed: bool = False,
        peak_price: float | None = None,
        stop_loss_price: float | None = None,
        take_profit_price: float | None = None,
        trailing_stop_price: float | None = None,
        realized_pnl: float = 0.0,
        non_tradeable: bool = False,
        settled: bool = False,
        settlement_label: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO copied_positions(
                    whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price, last_price, tp_armed,
                    peak_price, stop_loss_price, take_profit_price, trailing_stop_price,
                    realized_pnl, non_tradeable, settled, settlement_label, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(whale_wallet, asset) DO UPDATE SET
                    market_slug = COALESCE(excluded.market_slug, copied_positions.market_slug),
                    title = COALESCE(excluded.title, copied_positions.title),
                    outcome = COALESCE(excluded.outcome, copied_positions.outcome),
                    net_size = excluded.net_size,
                    net_usdc = excluded.net_usdc,
                    entry_price = excluded.entry_price,
                    last_price = excluded.last_price,
                    tp_armed = excluded.tp_armed,
                    peak_price = excluded.peak_price,
                    stop_loss_price = excluded.stop_loss_price,
                    take_profit_price = excluded.take_profit_price,
                    trailing_stop_price = excluded.trailing_stop_price,
                    realized_pnl = excluded.realized_pnl,
                    non_tradeable = excluded.non_tradeable,
                    settled = excluded.settled,
                    settlement_label = excluded.settlement_label,
                    updated_at = excluded.updated_at
                """,
                (
                    whale_wallet.lower(),
                    asset,
                    market_slug,
                    title,
                    outcome,
                    net_size,
                    net_usdc,
                    entry_price,
                    last_price,
                    int(tp_armed),
                    peak_price,
                    stop_loss_price,
                    take_profit_price,
                    trailing_stop_price,
                    realized_pnl,
                    int(non_tradeable),
                    int(settled),
                    settlement_label,
                    now,
                ),
            )

    def list_open_positions(self) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price, last_price, tp_armed,
                       peak_price, stop_loss_price, take_profit_price, trailing_stop_price,
                       realized_pnl, non_tradeable, settled, settlement_label, updated_at
                FROM copied_positions
                WHERE net_size > 0
                ORDER BY updated_at DESC
                """
            ).fetchall()
            return list(rows)

    def list_settled_positions(self, limit: int = 50) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price, last_price, tp_armed,
                       peak_price, stop_loss_price, take_profit_price, trailing_stop_price,
                       realized_pnl, non_tradeable, settled, settlement_label, updated_at
                FROM copied_positions
                WHERE settled = 1
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return list(rows)

    def mark_position_non_tradeable(self, whale_wallet: str, asset: str, non_tradeable: bool = True) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE copied_positions
                SET non_tradeable = ?, updated_at = ?
                WHERE whale_wallet = ? AND asset = ?
                """,
                (
                    int(non_tradeable),
                    datetime.now(timezone.utc).isoformat(),
                    whale_wallet.lower(),
                    asset,
                ),
            )

    def settle_winning_asset(self, asset: str) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price, last_price,
                       realized_pnl, non_tradeable
                FROM copied_positions
                WHERE asset = ? AND net_size > 0 AND settled = 0
                """,
                (asset,),
            ).fetchall()
            now = datetime.now(timezone.utc).isoformat()
            for row in rows:
                realized = float(row["realized_pnl"] or 0) + float(row["net_size"] or 0) - float(row["net_usdc"] or 0)
                conn.execute(
                    """
                    UPDATE copied_positions
                    SET net_size = 0,
                        net_usdc = 0,
                        last_price = 1.0,
                        non_tradeable = 1,
                        settled = 1,
                        settlement_label = 'resolved_win',
                        realized_pnl = ?,
                        updated_at = ?
                    WHERE whale_wallet = ? AND asset = ?
                    """,
                    (realized, now, row["whale_wallet"], asset),
                )
            return list(rows)

    def settle_losing_positions(self, market_slug: str, winning_asset: str) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT whale_wallet, asset, market_slug, title, outcome, net_size, net_usdc, entry_price,
                       last_price, realized_pnl, non_tradeable
                FROM copied_positions
                WHERE market_slug = ? AND asset != ? AND net_size > 0 AND settled = 0
                """,
                (market_slug, winning_asset),
            ).fetchall()
            now = datetime.now(timezone.utc).isoformat()
            for row in rows:
                realized = float(row["realized_pnl"] or 0) - float(row["net_usdc"] or 0)
                conn.execute(
                    """
                    UPDATE copied_positions
                    SET net_size = 0,
                        net_usdc = 0,
                        last_price = 0.0,
                        non_tradeable = 1,
                        settled = 1,
                        settlement_label = 'resolved_loss',
                        realized_pnl = ?,
                        updated_at = ?
                    WHERE whale_wallet = ? AND asset = ?
                    """,
                    (realized, now, row["whale_wallet"], row["asset"]),
                )
            return list(rows)

    def get_paper_pnl_stats(self) -> dict[str, float]:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(realized_pnl), 0) AS realized_pnl,
                    COALESCE(SUM(
                        CASE
                            WHEN net_size > 0 AND entry_price IS NOT NULL AND last_price IS NOT NULL
                            THEN (last_price - entry_price) * net_size
                            ELSE 0
                        END
                    ), 0) AS unrealized_pnl,
                    COALESCE(SUM(
                        CASE
                            WHEN net_size > 0 AND last_price IS NOT NULL
                            THEN net_size * last_price
                            ELSE 0
                        END
                    ), 0) AS marked_value,
                    COUNT(CASE WHEN net_size > 0 THEN 1 END) AS open_positions
                FROM copied_positions
                """
            ).fetchone()
            realized = float(row["realized_pnl"] or 0)
            unrealized = float(row["unrealized_pnl"] or 0)
            return {
                "realized_pnl": realized,
                "unrealized_pnl": unrealized,
                "total_pnl": realized + unrealized,
                "marked_value": float(row["marked_value"] or 0),
                "open_positions": float(row["open_positions"] or 0),
            }

    def count_open_positions_for_asset(self, asset: str) -> int:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM copied_positions WHERE asset = ? AND net_size > 0",
                (asset,),
            ).fetchone()
            return int(row["c"])

    def record_execution(
        self,
        whale_wallet: str,
        tx_hash: str,
        asset: str,
        side: str,
        requested_size: float,
        requested_usdc: float,
        executed_size: float,
        executed_price: float | None,
        status: str,
        error: str | None,
        title: str | None,
        outcome: str | None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO execution_log(
                    whale_wallet, tx_hash, asset, side, requested_size, requested_usdc, executed_size,
                    executed_price, status, error, title, outcome, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    whale_wallet.lower(),
                    tx_hash,
                    asset,
                    side,
                    requested_size,
                    requested_usdc,
                    executed_size,
                    executed_price,
                    status,
                    error,
                    title,
                    outcome,
                    now,
                ),
            )

    def get_stats(self) -> dict[str, float]:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_trades,
                    SUM(CASE WHEN status = 'filled' THEN 1 ELSE 0 END) AS filled_trades,
                    SUM(CASE WHEN status = 'dry_run' THEN 1 ELSE 0 END) AS dry_run_trades,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_trades,
                    COALESCE(SUM(requested_usdc), 0) AS requested_notional
                FROM execution_log
                """
            ).fetchone()
            return {key: float(row[key] or 0) for key in row.keys()}

    def get_recent_executions(self, limit: int = 10) -> list[sqlite3.Row]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT whale_wallet, asset, side, requested_usdc, status, title, outcome, created_at
                FROM execution_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return list(rows)

    def clear_trading_state(self) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM seen_activities")
            conn.execute("DELETE FROM copied_positions")
            conn.execute("DELETE FROM execution_log")
            conn.execute("DELETE FROM runtime_state WHERE key = 'paper_cash_balance'")
