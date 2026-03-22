from __future__ import annotations

from html import escape

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from polymarket_copybot.clients.data_api import PolymarketDataAPI
from polymarket_copybot.clients.polygon_rpc import PolygonRPCClient
from polymarket_copybot.core.config import AppConfig
from polymarket_copybot.repositories.sqlite_store import SQLiteStore
from polymarket_copybot.services.analytics import AnalyticsService
from polymarket_copybot.services.tpsl import PriceCache
from polymarket_copybot.web.security import (
    SESSION_COOKIE,
    build_session_token,
    ensure_authenticated,
)


def create_web_app(
    config: AppConfig,
    store: SQLiteStore,
    analytics: AnalyticsService,
    data_api: PolymarketDataAPI,
    polygon_rpc: PolygonRPCClient,
    price_cache: PriceCache,
) -> FastAPI:
    app = FastAPI(title="Polymarket Copybot Panel")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.web_allowed_hosts)

    def fmt4(value: float | int | None) -> str:
        numeric = float(value or 0.0)
        if abs(numeric) < 0.00005:
            numeric = 0.0
        return f"{numeric:.4f}"

    def require_auth(request: Request) -> None:
        ensure_authenticated(
            request,
            auth_disabled=config.web_auth_disabled,
            session_secret=config.web_session_secret,
            api_key=config.web_admin_api_key,
        )

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(error: str = "") -> str:
        error_block = (
            f'<p style="color:#b42318;margin-top:0;">{escape(error)}</p>'
            if error
            else ""
        )
        return f"""
        <html>
          <head>
            <title>Copybot Login</title>
            <style>
              body {{
                margin:0;
                min-height:100vh;
                display:grid;
                place-items:center;
                font-family:"Iowan Old Style","Palatino Linotype",serif;
                background:linear-gradient(135deg,#14213d,#2a9d8f);
              }}
              .card {{
                width:min(420px, calc(100vw - 32px));
                background:#fffdf8;
                border-radius:24px;
                padding:28px;
                box-shadow:0 18px 50px rgba(0,0,0,0.18);
              }}
              input {{
                width:100%;
                box-sizing:border-box;
                padding:12px 14px;
                margin:12px 0 16px;
                border-radius:12px;
                border:1px solid #d9cdb7;
              }}
              button {{
                width:100%;
                padding:12px 14px;
                border:0;
                border-radius:999px;
                background:#14213d;
                color:white;
                cursor:pointer;
              }}
            </style>
          </head>
          <body>
            <main class="card">
              <h1>Polymarket Copybot</h1>
              <p>Sign in to access the operator panel.</p>
              {error_block}
              <form method="post" action="/login">
                <input type="password" name="password" placeholder="Admin password" required />
                <button type="submit">Sign in</button>
              </form>
            </main>
          </body>
        </html>
        """

    @app.post("/login")
    async def login(password: str = Form(...)) -> RedirectResponse:
        if config.web_auth_disabled:
            return RedirectResponse("/", status_code=303)
        if not config.web_admin_password or password != config.web_admin_password:
            return RedirectResponse("/login?error=Invalid%20password", status_code=303)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=build_session_token(config.web_session_secret),
            httponly=True,
            samesite="lax",
            secure=False,
            max_age=60 * 60 * 12,
        )
        return response

    @app.post("/logout")
    async def logout() -> RedirectResponse:
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        return response

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request) -> str:
        require_auth(request)
        usdc = await polygon_rpc.get_usdc_balance(config.proxy_wallet)
        native = await polygon_rpc.get_native_balance(config.proxy_wallet)
        balance = await data_api.fetch_balance_snapshot(config.proxy_wallet, usdc, native)

        copying = store.get_runtime_flag("copying_enabled") == "1"
        whales = store.list_whales()
        recent = store.get_recent_executions(limit=15)
        positions = store.list_open_positions()
        settled_positions = store.list_settled_positions(limit=20)
        stats = store.get_stats()
        paper = store.get_paper_pnl_stats()

        whale_rows = "".join(
            f"""
            <tr>
              <td><code>{row['wallet']}</code></td>
              <td>{row['nickname'] or ''}</td>
              <td>
                <form method="post" action="/whales/remove" style="display:inline;">
                  <input type="hidden" name="wallet" value="{row['wallet']}">
                  <button type="submit">Remove</button>
                </form>
              </td>
            </tr>
            """
            for row in whales
        ) or '<tr><td colspan="3">No whales configured</td></tr>'

        position_rows = "".join(
            f"""
            <tr>
              <td><code>{row['asset']}</code></td>
              <td><code>{row['whale_wallet']}</code></td>
              <td>{fmt4(row['net_size'])}</td>
              <td>{fmt4(row['net_usdc'])}</td>
              <td>{fmt4(row['entry_price'])}</td>
              <td>{fmt4(row['last_price'])}</td>
              <td>{'yes' if bool(row['tp_armed']) else 'no'}</td>
              <td>{'yes' if bool(row['non_tradeable']) else 'no'}</td>
              <td>{row['settlement_label'] or ('yes' if bool(row['settled']) else 'no')}</td>
              <td>{fmt4(row['realized_pnl'])}</td>
            </tr>
            """
            for row in positions
        ) or '<tr><td colspan="10">No open copied positions</td></tr>'

        execution_rows = "".join(
            f"""
            <tr>
              <td>{row['created_at'][:19]}</td>
              <td><code>{row['whale_wallet']}</code></td>
              <td>{row['side']}</td>
              <td>{float(row['requested_usdc']):.2f}</td>
              <td>{row['status']}</td>
              <td>{row['title'] or row['asset']}</td>
            </tr>
            """
            for row in recent
        ) or '<tr><td colspan="6">No executions yet</td></tr>'

        settled_rows = "".join(
            f"""
            <tr>
              <td><code>{row['asset']}</code></td>
              <td><code>{row['whale_wallet']}</code></td>
              <td><span class="pill {'pill-win' if row['settlement_label'] == 'resolved_win' else 'pill-loss' if row['settlement_label'] == 'resolved_loss' else 'pill-neutral'}">{row['settlement_label'] or 'settled'}</span></td>
              <td>{fmt4(row['entry_price'])}</td>
              <td>{fmt4(row['last_price'])}</td>
              <td><span class="{'pnl-pos' if float(row['realized_pnl'] or 0) > 0 else 'pnl-neg' if float(row['realized_pnl'] or 0) < 0 else 'pnl-flat'}">{fmt4(row['realized_pnl'])}</span></td>
            </tr>
            """
            for row in settled_positions
        ) or '<tr><td colspan="6">No settled positions yet</td></tr>'

        price_items = "".join(
            f"<li><code>{asset}</code>: {price:.4f}</li>"
            for asset, price in sorted(price_cache.snapshot().items())
        ) or "<li>No cached prices yet</li>"

        return f"""
        <html>
          <head>
            <title>Polymarket Copybot Panel</title>
            <style>
              :root {{
                --bg: #f4efe4;
                --ink: #14213d;
                --card: #fffdf8;
                --accent: #e76f51;
                --accent-2: #2a9d8f;
                --line: #d9cdb7;
              }}
              body {{
                margin: 0;
                font-family: "Iowan Old Style", "Palatino Linotype", serif;
                background:
                  radial-gradient(circle at top right, rgba(231,111,81,0.15), transparent 30%),
                  linear-gradient(135deg, #f4efe4, #efe4cf);
                color: var(--ink);
              }}
              .wrap {{
                max-width: 1200px;
                margin: 0 auto;
                padding: 32px 20px 48px;
              }}
              .hero {{
                display: grid;
                grid-template-columns: 2fr 1fr;
                gap: 20px;
                margin-bottom: 20px;
              }}
              .card {{
                background: var(--card);
                border: 1px solid var(--line);
                border-radius: 18px;
                padding: 20px;
                box-shadow: 0 8px 24px rgba(20,33,61,0.06);
              }}
              h1,h2 {{
                margin-top: 0;
              }}
              .status {{
                display: inline-block;
                padding: 6px 12px;
                border-radius: 999px;
                color: white;
                background: {'var(--accent-2)' if copying else 'var(--accent)'};
              }}
              .metrics {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
                gap: 12px;
              }}
              .metric {{
                padding: 14px;
                border-radius: 14px;
                background: #fbf7ef;
                border: 1px solid var(--line);
              }}
              .metric strong {{
                display: block;
                font-size: 1.4rem;
                margin-top: 4px;
              }}
              .grid {{
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
                gap: 20px;
              }}
              .wide-grid {{
                display: grid;
                grid-template-columns: minmax(600px, 1.45fr) minmax(420px, 1fr);
                gap: 20px;
              }}
              table {{
                width: 100%;
                border-collapse: collapse;
                font-size: 0.95rem;
                table-layout: fixed;
              }}
              th, td {{
                text-align: left;
                padding: 10px 8px;
                border-bottom: 1px solid var(--line);
                vertical-align: top;
              }}
              td code {{
                display: inline-block;
                max-width: 100%;
                overflow-wrap: anywhere;
                white-space: normal;
              }}
              .wallet-col {{
                width: 68%;
              }}
              .nick-col {{
                width: 16%;
              }}
              .action-col {{
                width: 16%;
              }}
              .num {{
                white-space: nowrap;
              }}
              .pill {{
                display: inline-block;
                padding: 4px 10px;
                border-radius: 999px;
                font-size: 0.85rem;
                border: 1px solid transparent;
              }}
              .pill-win {{
                background: rgba(42, 157, 143, 0.12);
                color: #176b61;
                border-color: rgba(42, 157, 143, 0.28);
              }}
              .pill-loss {{
                background: rgba(231, 111, 81, 0.12);
                color: #a23d25;
                border-color: rgba(231, 111, 81, 0.28);
              }}
              .pill-neutral {{
                background: rgba(20, 33, 61, 0.08);
                color: #14213d;
                border-color: rgba(20, 33, 61, 0.14);
              }}
              .pnl-pos {{
                color: #176b61;
                font-weight: 600;
              }}
              .pnl-neg {{
                color: #a23d25;
                font-weight: 600;
              }}
              .pnl-flat {{
                color: #4d5b7c;
                font-weight: 600;
              }}
              form.inline, .actions form {{
                display: inline-block;
                margin-right: 8px;
              }}
              input {{
                width: 100%;
                padding: 10px 12px;
                border-radius: 10px;
                border: 1px solid var(--line);
                margin-bottom: 10px;
                box-sizing: border-box;
                background: white;
              }}
              button {{
                cursor: pointer;
                border: 0;
                padding: 10px 14px;
                border-radius: 999px;
                color: white;
                background: var(--ink);
              }}
              button.secondary {{
                background: var(--accent-2);
              }}
              ul {{
                padding-left: 20px;
                margin-bottom: 0;
              }}
              @media (max-width: 760px) {{
                .hero {{
                  grid-template-columns: 1fr;
                }}
                .wide-grid {{
                  grid-template-columns: 1fr;
                }}
                .wrap {{
                  padding: 20px 14px 36px;
                }}
              }}
            </style>
          </head>
          <body>
            <div class="wrap">
              <div class="hero">
                <section class="card">
                  <h1>Polymarket Copybot</h1>
                  <p class="status">{'Copying enabled' if copying else 'Copying disabled'}</p>
                  <div class="actions" style="margin-top:16px;">
                    <form method="post" action="/control/start" class="inline"><button class="secondary" type="submit">Start</button></form>
                    <form method="post" action="/control/stop" class="inline"><button type="submit">Stop</button></form>
                    <form method="post" action="/logout" class="inline"><button type="submit">Logout</button></form>
                  </div>
                  <div class="metrics" style="margin-top:20px;">
                    <div class="metric">USDC<strong>{fmt4(balance.usdc_balance)}</strong></div>
                    <div class="metric">Positions<strong>{fmt4(balance.position_value)}</strong></div>
                    <div class="metric">Equity<strong>{fmt4(balance.total_equity)}</strong></div>
                    <div class="metric">POL/MATIC<strong>{fmt4(balance.native_balance)}</strong></div>
                    <div class="metric">Trades<strong>{int(stats['total_trades'])}</strong></div>
                    <div class="metric">Open positions<strong>{len(positions)}</strong></div>
                    <div class="metric">Paper realized<strong>{fmt4(paper['realized_pnl'])}</strong></div>
                    <div class="metric">Paper unrealized<strong>{fmt4(paper['unrealized_pnl'])}</strong></div>
                    <div class="metric">Paper total<strong>{fmt4(paper['total_pnl'])}</strong></div>
                  </div>
                </section>
                <section class="card">
                  <h2>Add whale</h2>
                  <form method="post" action="/whales/add">
                    <input name="wallet" placeholder="0x..." required>
                    <input name="nickname" placeholder="nickname (optional)">
                    <button class="secondary" type="submit">Add whale</button>
                  </form>
                  <h2 style="margin-top:24px;">Price cache</h2>
                  <ul>{price_items}</ul>
                </section>
              </div>

              <div class="wide-grid">
                <section class="card">
                  <h2>Tracked whales</h2>
                  <table>
                    <thead><tr><th class="wallet-col">Wallet</th><th class="nick-col">Nickname</th><th class="action-col">Action</th></tr></thead>
                    <tbody>{whale_rows}</tbody>
                  </table>
                </section>
                <section class="card">
                  <h2>Open copied positions</h2>
                  <table>
                    <thead><tr><th>Asset</th><th>Whale</th><th class="num">Size</th><th class="num">USDC</th><th class="num">Entry</th><th class="num">Last</th><th>TP armed</th><th>Frozen</th><th>Settled</th><th class="num">Realized</th></tr></thead>
                    <tbody>{position_rows}</tbody>
                  </table>
                </section>
              </div>

              <section class="card" style="margin-top:20px;">
                <h2>Recent executions</h2>
                <table>
                  <thead><tr><th>Time</th><th>Whale</th><th>Side</th><th>USDC</th><th>Status</th><th>Title</th></tr></thead>
                  <tbody>{execution_rows}</tbody>
                </table>
              </section>

              <section class="card" style="margin-top:20px;">
                <h2>Settled positions</h2>
                <table>
                  <thead><tr><th>Asset</th><th>Whale</th><th>Settlement</th><th>Entry</th><th>Exit</th><th>Realized</th></tr></thead>
                  <tbody>{settled_rows}</tbody>
                </table>
              </section>
            </div>
          </body>
        </html>
        """

    @app.get("/api/status")
    async def api_status(request: Request) -> dict[str, object]:
        require_auth(request)
        usdc = await polygon_rpc.get_usdc_balance(config.proxy_wallet)
        native = await polygon_rpc.get_native_balance(config.proxy_wallet)
        balance = await data_api.fetch_balance_snapshot(config.proxy_wallet, usdc, native)
        return {
            "copying_enabled": store.get_runtime_flag("copying_enabled") == "1",
            "balance": {
                "usdc": balance.usdc_balance,
                "positions_value": balance.position_value,
                "native": balance.native_balance,
                "equity": balance.total_equity,
            },
            "stats": store.get_stats(),
            "paper": store.get_paper_pnl_stats(),
            "whales": [
                {"wallet": row["wallet"], "nickname": row["nickname"]}
                for row in store.list_whales()
            ],
            "open_positions": [
                {
                    "whale_wallet": row["whale_wallet"],
                    "asset": row["asset"],
                    "net_size": row["net_size"],
                    "entry_price": row["entry_price"],
                    "last_price": row["last_price"],
                    "non_tradeable": row["non_tradeable"],
                    "settled": row["settled"],
                    "settlement_label": row["settlement_label"],
                    "realized_pnl": row["realized_pnl"],
                }
                for row in store.list_open_positions()
            ],
            "settled_positions": [
                {
                    "whale_wallet": row["whale_wallet"],
                    "asset": row["asset"],
                    "settlement_label": row["settlement_label"],
                    "entry_price": row["entry_price"],
                    "last_price": row["last_price"],
                    "realized_pnl": row["realized_pnl"],
                }
                for row in store.list_settled_positions(limit=20)
            ],
        }

    @app.post("/control/start")
    async def start_copying(request: Request) -> RedirectResponse:
        require_auth(request)
        store.set_runtime_flag("copying_enabled", "1")
        return RedirectResponse("/", status_code=303)

    @app.post("/control/stop")
    async def stop_copying(request: Request) -> RedirectResponse:
        require_auth(request)
        store.set_runtime_flag("copying_enabled", "0")
        return RedirectResponse("/", status_code=303)

    @app.post("/whales/add")
    async def add_whale(
        request: Request,
        wallet: str = Form(...),
        nickname: str = Form(default=""),
    ) -> RedirectResponse:
        require_auth(request)
        store.add_whale(wallet, nickname or None)
        return RedirectResponse("/", status_code=303)

    @app.post("/whales/remove")
    async def remove_whale(request: Request, wallet: str = Form(...)) -> RedirectResponse:
        require_auth(request)
        store.remove_whale(wallet)
        return RedirectResponse("/", status_code=303)

    return app
