# Polymarket Copybot

Production-style Python project for copying trades from selected Polymarket whales, with a Telegram control bot for daily operations.

## What is implemented

- Whale monitoring through Polymarket Data API `GET /activity?user={address}`
- Explicit `strict_mirrored` behavior: only real mirrored buys are opened, and sells act only on your actual mirrored positions
- Optional `exact_notional` mode for 1:1 whale notional copy, still capped by your available balance and limits
- Proportional copy sizing based on follower equity vs whale equity
- Market-order execution through the official `py-clob-client`
- Automatic take-profit, stop-loss, and trailing-stop management for copied positions
- WebSocket market price feed from the official Polymarket market channel
- Local SQLite state store for whales, dedupe, execution log, and copied positions
- Telegram bot commands for:
  - start and stop copying
  - add and remove whales
  - current wallet balance
  - copied trade count
  - current engine status
- FastAPI operator panel with browser dashboard and control actions
- Dry-run mode for safe testing before trading live

## Architecture

- `src/polymarket_copybot/clients`
  - `data_api.py`: public Polymarket Data API access
  - `polygon_rpc.py`: USDC and native POL/MATIC balance reads from Polygon RPC
  - `clob.py`: authenticated order execution through `py-clob-client`
  - `market_stream.py`: official Polymarket market WebSocket subscription
- `src/polymarket_copybot/services`
  - `copier.py`: polling loop and orchestration
  - `risk.py`: sizing, reserve checks, exposure limits
  - `tpsl.py`: automatic TP/SL lifecycle for copied positions
  - `analytics.py`: operator-facing reports
- `src/polymarket_copybot/bot`
  - `telegram_bot.py`: Telegram control plane
- `src/polymarket_copybot/web`
  - `app.py`: FastAPI dashboard and control endpoints
- `src/polymarket_copybot/repositories`
  - `sqlite_store.py`: persistence and runtime state

## Why this design

This structure intentionally separates:

- market data ingestion
- risk decisions
- exchange execution
- operator controls
- persistence

That makes it much easier to harden the bot later with:

- WebSocket or RTDS-based whale monitoring
- take-profit and stop-loss logic
- per-whale allocation rules
- PnL attribution
- Prometheus or Grafana monitoring
- FastAPI admin panel

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
cp .env.example .env
```

Fill in `.env` with:

- `POLYMARKET_PROXY_WALLET`
- `POLYMARKET_FUNDER`
- `POLYMARKET_PRIVATE_KEY`
- optionally `POLYMARKET_API_KEY`, `POLYMARKET_API_SECRET`, `POLYMARKET_API_PASSPHRASE`
- `POLYGON_RPC_URL`
- `TELEGRAM_BOT_TOKEN`

## Commands

Service commands:

```bash
polymarket-copybot init-db
polymarket-copybot run-worker
polymarket-copybot run-risk-worker
polymarket-copybot run-bot
polymarket-copybot run-web
polymarket-copybot run-all
```

Utility commands:

```bash
polymarket-copybot clear-state
polymarket-copybot check-balance
polymarket-copybot check-balance --wallet 0xabc...
polymarket-copybot export-whale-trades 0xabc...
polymarket-copybot export-whale-trades 0xabc... --outfile whale_trades.json --page-size 100 --max-pages 300
```

What they do:

- `init-db`: initialize the SQLite database
- `run-worker`: start the whale trade polling/copy worker
- `run-risk-worker`: start TP/SL management worker
- `run-bot`: start the Telegram control bot
- `run-web`: start the FastAPI web panel
- `run-all`: start worker, risk worker, web panel, and Telegram bot together
- `clear-state`: clear positions, execution history, and seen activities from the previous session
- `check-balance`: print your configured follower wallet balance snapshot
- `check-balance --wallet 0x...`: print balance snapshot for any specific wallet, including a whale
- `export-whale-trades 0x...`: collect and save as many historical `TRADE` events as the Data API allows for a whale wallet
- on first worker start the bot bootstraps recent whale trades into SQLite and marks them seen without executing copy trades

Examples:

```bash
python -m polymarket_copybot.cli check-balance
python -m polymarket_copybot.cli check-balance --wallet 0xf247584e41117bbbe4cc06e4d2c95741792a5216
python -m polymarket_copybot.cli clear-state
python -m polymarket_copybot.cli export-whale-trades 0x29bc82f761749e67fa00d62896bc6855097b683c --outfile whale_trades.json --page-size 100 --max-pages 300
```

Web panel default URL:

```text
http://127.0.0.1:8000
```

## Exposing the panel on a VPS

Minimum hardening added in this project:

- browser login with signed session cookie
- API key for `/api/status`
- trusted host filtering
- local-first defaults in `.env.example`

Recommended env values before public exposure:

```text
WEB_HOST=127.0.0.1
WEB_PORT=8000
WEB_AUTH_DISABLED=false
WEB_ADMIN_PASSWORD=very-strong-password
WEB_ADMIN_API_KEY=random-long-api-key
WEB_SESSION_SECRET=random-long-session-secret
WEB_ALLOWED_HOSTS=copybot.example.com
```

Example API call:

```bash
curl -H "X-Admin-API-Key: your_api_key" http://127.0.0.1:8000/api/status
```

Reverse proxy example:

- Nginx config: [nginx-copybot.conf](/Users/gleb/PycharmProjects/PolymarketTradingBot/deploy/nginx-copybot.conf)
- Put TLS in front with Let's Encrypt or your preferred certificate manager
- Keep Uvicorn bound to `127.0.0.1`, not `0.0.0.0`, when Nginx is terminating traffic

## Telegram commands

```text
/status
/start_copying
/stop_copying
/whales
/addwhale 0xabc... top_trader
/removewhale 0xabc...
/stats
/balance
```

## Important limitations and next steps

- The bot currently detects whale trades by polling Data API activity. This is reliable enough for v1, but slower than WebSocket or RTDS.
- In `strict_mirrored` mode the bot never tries to catch up skipped tiny buys and never sells more than your actual mirrored position.
- In `exact_notional` mode the bot tries to buy the same USDC notional as the whale, but still respects your reserve, max trade cap, and live minimum size.
- Position exits now use TP/SL and trailing-stop logic fed by WebSocket prices plus REST fallback.
- Market-order execution uses `POLYMARKET_PRIVATE_KEY` for signing and will reuse `POLYMARKET_API_KEY/SECRET/PASSPHRASE` if you provide them; otherwise it derives creds on startup.
- You should test it in `DRY_RUN=true` first.
- SELL mirroring currently reduces only the locally tracked copied position for a whale and asset. A more exact implementation should reconcile against full fill history.
- Slippage protection can be extended with order book checks before posting.
- The web panel is intentionally lightweight and local-first; if you expose it to the internet, add authentication and a reverse proxy.
- This repo now includes basic auth controls, but for serious public deployment you should still add HTTPS, firewall rules, fail2ban/rate limits, and process supervision.

## Source ideas used

The implementation borrows the strongest patterns commonly used in Polymarket copy-trading repos:

- polling whale activity
- proportional sizing
- persistent execution history
- operator bot for start/stop and whale management

It is written from scratch as a maintainable Python service rather than as a single-file bot.
