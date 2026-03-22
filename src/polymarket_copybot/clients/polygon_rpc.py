from __future__ import annotations

import httpx


class PolygonRPCClient:
    USDC_DECIMALS = 6
    NATIVE_DECIMALS = 18
    BALANCE_OF_SELECTOR = "70a08231"

    def __init__(self, rpc_url: str, usdc_contract: str, timeout: float = 15.0) -> None:
        self.rpc_url = rpc_url
        self.usdc_contract = usdc_contract
        self.timeout = timeout

    async def _rpc(self, method: str, params: list[object]) -> object:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self.rpc_url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise RuntimeError(str(payload["error"]))
        return payload["result"]

    async def get_usdc_balance(self, wallet: str) -> float:
        wallet_data = wallet.lower().replace("0x", "").rjust(64, "0")
        result = await self._rpc(
            "eth_call",
            [
                {"to": self.usdc_contract, "data": f"0x{self.BALANCE_OF_SELECTOR}{wallet_data}"},
                "latest",
            ],
        )
        raw = int(str(result), 16)
        return raw / (10 ** self.USDC_DECIMALS)

    async def get_native_balance(self, wallet: str) -> float:
        result = await self._rpc("eth_getBalance", [wallet, "latest"])
        raw = int(str(result), 16)
        return raw / (10 ** self.NATIVE_DECIMALS)
