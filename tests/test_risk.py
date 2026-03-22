import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.domain.models import BalanceSnapshot, TradeActivity
from polymarket_copybot.repositories.sqlite_store import SQLiteStore
from polymarket_copybot.services.risk import RiskManager


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        app_env="test",
        log_level="INFO",
        proxy_wallet="0xfollower",
        funder="0xfollower",
        private_key="x",
        api_key="",
        api_secret="",
        api_passphrase="",
        signature_type=1,
        chain_id=137,
        clob_url="https://clob.polymarket.com",
        data_api_url="https://data-api.polymarket.com",
        gamma_api_url="https://gamma-api.polymarket.com",
        polygon_rpc_url="https://polygon-rpc.com",
        polygon_usdc_contract="0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",
        database_path=tmp_path / "test.sqlite3",
        poll_interval_seconds=1,
        copy_mode="strict_mirrored",
        trade_multiplier=1.0,
        min_copy_trade_usdc=5.0,
        max_copy_trade_usdc=100.0,
        min_live_buy_usdc=1.0,
        max_slippage_bps=250,
        max_open_trades_per_asset=3,
        min_usdc_reserve=25.0,
        stop_loss_pct=0.12,
        take_profit_pct=0.15,
        trailing_stop_pct=0.08,
        dry_run_starting_balance=100.0,
        dry_run=True,
        telegram_bot_token="",
        telegram_allowed_user_ids=[],
        web_enabled=True,
        web_host="127.0.0.1",
        web_port=8000,
        web_auth_disabled=False,
        web_admin_password="password",
        web_admin_api_key="api-key",
        web_session_secret="session-secret",
        web_allowed_hosts=["127.0.0.1", "localhost"],
    )


class RiskTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.config = _config(self.tmp_path)
        self.store = SQLiteStore(self.config.database_path)
        self.store.initialize()
        self.risk = RiskManager(self.config, self.store)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_build_decision_for_buy(self) -> None:
        activity = TradeActivity(
            whale_wallet="0xwhale",
            tx_hash="0xabc",
            timestamp=1,
            side="BUY",
            asset="123",
            market_slug="will-x",
            title="Will X happen?",
            outcome="Yes",
            price=0.5,
            size=100,
            usdc_size=50,
        )
        follower = BalanceSnapshot(wallet="0xfollower", usdc_balance=200, position_value=50, native_balance=2)
        whale = BalanceSnapshot(wallet="0xwhale", usdc_balance=1000, position_value=500, native_balance=10)

        decision = self.risk.build_decision(activity, follower, whale)

        self.assertIsNotNone(decision)
        self.assertEqual(decision.side, "BUY")
        self.assertGreaterEqual(decision.requested_usdc, 5)
        self.assertLessEqual(decision.requested_usdc, 100)

    def test_dedupe_activity(self) -> None:
        inserted_once = self.store.record_activity_if_new(
            dedupe_key="tx:asset:BUY:1",
            whale_wallet="0xwhale",
            tx_hash="tx",
            asset="asset",
            side="BUY",
            timestamp=1,
        )
        inserted_twice = self.store.record_activity_if_new(
            dedupe_key="tx:asset:BUY:1",
            whale_wallet="0xwhale",
            tx_hash="tx",
            asset="asset",
            side="BUY",
            timestamp=1,
        )

        self.assertTrue(inserted_once)
        self.assertFalse(inserted_twice)

    def test_realized_pnl_updates_on_sell(self) -> None:
        self.store.upsert_position(
            whale_wallet="0xwhale",
            asset="asset-1",
            market_slug="market-1",
            title="Test market",
            outcome="Yes",
            net_size=10.0,
            net_usdc=5.0,
            entry_price=0.5,
            last_price=0.5,
            tp_armed=False,
            peak_price=0.5,
            stop_loss_price=0.4,
            take_profit_price=0.6,
            trailing_stop_price=None,
            realized_pnl=0.0,
        )

        from polymarket_copybot.domain.models import CopyDecision

        decision = CopyDecision(
            whale_wallet="0xwhale",
            tx_hash="sell-1",
            side="SELL",
            asset="asset-1",
            market_slug="market-1",
            title=None,
            outcome=None,
            source_price=0.7,
            requested_size=5.0,
            requested_usdc=3.5,
            reason="test",
        )

        self.risk.apply_execution(decision, executed_size=5.0, executed_price=0.7)
        row = self.store.get_position("0xwhale", "asset-1")

        self.assertIsNotNone(row)
        self.assertAlmostEqual(float(row["realized_pnl"]), 1.0, places=6)


if __name__ == "__main__":
    unittest.main()
