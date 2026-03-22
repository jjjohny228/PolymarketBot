from __future__ import annotations

from polymarket_copybot.domain.models import BalanceSnapshot
from polymarket_copybot.repositories.sqlite_store import SQLiteStore


class AnalyticsService:
    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def format_status_report(self, balance: BalanceSnapshot) -> str:
        stats = self.store.get_stats()
        paper = self.store.get_paper_pnl_stats()
        whales = self.store.list_whales()
        recent = self.store.get_recent_executions(limit=5)
        open_positions = self.store.list_open_positions()
        enabled = self.store.get_runtime_flag("copying_enabled") == "1"

        lines = [
            f"Copying: {'ON' if enabled else 'OFF'}",
            f"Tracked whales: {len(whales)}",
            f"Open copied positions: {len(open_positions)}",
            f"USDC: {balance.usdc_balance:.2f}",
            f"Positions value: {balance.position_value:.2f}",
            f"POL/MATIC: {balance.native_balance:.4f}",
            f"Total equity: {balance.total_equity:.2f}",
            f"Trades copied: {int(stats['total_trades'])}",
            f"Filled: {int(stats['filled_trades'])}",
            f"Dry-run: {int(stats['dry_run_trades'])}",
            f"Failed: {int(stats['failed_trades'])}",
            f"Paper realized PnL: {paper['realized_pnl']:.2f}",
            f"Paper unrealized PnL: {paper['unrealized_pnl']:.2f}",
            f"Paper total PnL: {paper['total_pnl']:.2f}",
        ]
        if recent:
            lines.append("")
            lines.append("Recent executions:")
            for row in recent:
                lines.append(
                    f"- {row['created_at'][:19]} | {row['side']} | {row['requested_usdc']:.2f} USDC | {row['status']} | {row['title'] or row['asset']}"
                )
        return "\n".join(lines)

    def format_whales(self) -> str:
        whales = self.store.list_whales()
        if not whales:
            return "No whales configured."
        return "\n".join(
            f"- {row['wallet']} ({row['nickname'] or 'no nickname'})"
            for row in whales
        )
