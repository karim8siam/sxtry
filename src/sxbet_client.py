from __future__ import annotations

import base64
import json
import secrets
import time
from typing import Any, Dict, List, Optional

import requests
from eth_account import Account
from eth_account.messages import encode_typed_data

from .models import OrderBookLevel, OrderBookSnapshot, SOCCER_SPORT_ID, SxMarket


ODDS_SCALE = 10**20
STEP_MULTIPLIER = 10**15
USDC_DECIMALS = 6

OBV3_ORDER_TYPES: Dict[str, List[Dict[str, str]]] = {
    "Order": [
        {"name": "marketHash", "type": "bytes32"},
        {"name": "baseToken", "type": "address"},
        {"name": "totalBetSize", "type": "uint256"},
        {"name": "percentageOdds", "type": "uint256"},
        {"name": "salt", "type": "uint256"},
        {"name": "expiry", "type": "uint256"},
        {"name": "maker", "type": "address"},
        {"name": "isMakerBettingOutcomeOne", "type": "bool"},
    ]
}


def round_down_percentage_odds(raw_percentage_odds: int, odds_ladder_step_size: int) -> int:
    """
    Round percentageOdds (scaled by 10^20) down to the nearest valid OBv3 ladder step.
    Per SX.bet OBv3 spec: step = oddsLadderStepSize * 10^15.
    """
    step = odds_ladder_step_size * STEP_MULTIPLIER
    if step <= 0:
        raise ValueError("odds_ladder_step_size must be positive.")
    return (raw_percentage_odds // step) * step


def decimal_odds_to_percentage_odds(decimal_odds: float, odds_ladder_step_size: int = 125) -> int:
    """Convert decimal odds (e.g. 2.00) to OBv3 scaled percentageOdds rounded to the ladder."""
    if decimal_odds <= 1.0:
        raise ValueError(f"decimal_odds must be > 1.0, got {decimal_odds}")
    raw = int((1.0 / decimal_odds) * ODDS_SCALE)
    return round_down_percentage_odds(raw, odds_ladder_step_size)


def usdc_to_base_units(amount_usdc: float) -> int:
    """Convert USDC float amount (e.g. 2.50) to integer base units (6 decimals)."""
    if amount_usdc <= 0:
        raise ValueError(f"Stake must be positive, got {amount_usdc}")
    return int(round(amount_usdc * (10**USDC_DECIMALS)))


def decode_jwt_subject(jwt_token: str) -> Optional[str]:
    """Decode the 'sub' (wallet address) claim from a Centrifugo JWT without external deps."""
    parts = jwt_token.split(".")
    if len(parts) < 2:
        return None
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
        return payload.get("sub")
    except Exception:
        return None


class SxBetClient:
    """SX.bet OrderBook V3 REST & EIP-712 client."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.sx.bet",
        timeout: int = 15,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "x-sx-api-key": api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0",
            }
        )
        self._metadata_cache: Optional[Dict[str, Any]] = None

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        resp = self.session.request(
            method=method,
            url=url,
            params=params,
            json=json_body,
            timeout=self.timeout,
        )
        if not resp.ok:
            raise RuntimeError(f"SX.bet API {method} {path} failed ({resp.status_code}): {resp.text}")
        return resp.json()

    def get_metadata(self, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch OBv3 exchange metadata (EIP-712 domain, active USDC token, ladder step, limits)."""
        if self._metadata_cache is None or force_refresh:
            payload = self._request("GET", "/metadata/obv3")
            self._metadata_cache = payload["data"]
        return self._metadata_cache

    def get_balance(self) -> List[Dict[str, Any]]:
        """Fetch authenticated user's OBv3 balances."""
        payload = self._request("GET", "/user/balance-v3")
        return payload.get("data", {}).get("balances", [])

    def get_balance_summary_usdc(self) -> Dict[str, float]:
        """Return {'available': float, 'escrowed': float, 'total': float} in USDC."""
        available = 0
        escrowed = 0
        for bal in self.get_balance():
            available += int(bal.get("availableAmount", 0)) + int(bal.get("pendingAvailableAmount", 0))
            escrowed += int(bal.get("escrowedAmount", 0)) + int(bal.get("pendingEscrowAmount", 0))
        avail_usdc = max(0.0, available / (10**USDC_DECIMALS))
        esc_usdc = max(0.0, escrowed / (10**USDC_DECIMALS))
        return {
            "available": avail_usdc,
            "escrowed": esc_usdc,
            "total": avail_usdc + esc_usdc,
        }

    def get_active_positions(self) -> List[Dict[str, Any]]:
        """Fetch active / unsettled matched bets (positions) from GET /positions-v3."""
        payload = self._request(
            "GET",
            "/positions-v3",
            params={"status": "MATCHED,LOCKED", "perPage": 50},
        )
        return payload.get("data", {}).get("positions", [])

    def get_open_orders(self) -> List[Dict[str, Any]]:
        """Fetch user's open resting OBv3 orders from GET /orders-v3."""
        payload = self._request("GET", "/orders-v3")
        return payload.get("data", {}).get("orders", [])

    def count_running_bets(self) -> int:
        """
        Return count of currently active/running bets or open orders across:
          - Unsettled positions (/positions-v3?status=MATCHED,LOCKED)
          - Open resting orders (/orders-v3)
          - Escrowed balance (/user/balance-v3)
        """
        positions = self.get_active_positions()
        open_orders = self.get_open_orders()
        count = len(positions) + len(open_orders)
        if count > 0:
            return count

        for bal in self.get_balance():
            escrowed = int(bal.get("escrowedAmount", 0))
            pending = int(bal.get("pendingEscrowAmount", 0))
            if escrowed > 0 or pending > 0:
                return 1
        return 0

    def get_realtime_token(self) -> str:
        """Fetch authenticated Centrifugo WebSocket token."""
        payload = self._request("GET", "/user/realtime-token-v3/api-key")
        return payload["token"]

    def get_account_address(self) -> Optional[str]:
        """Resolve the EVM address linked to this API key via the realtime JWT 'sub' claim."""
        token = self.get_realtime_token()
        return decode_jwt_subject(token)

    def get_active_soccer_markets(self, max_pages: int = 40, page_size: int = 100) -> List[SxMarket]:
        """Fetch active Soccer (sportId=5) markets across ALL leagues worldwide."""
        markets: List[SxMarket] = []
        next_key: Optional[str] = None

        for _ in range(max_pages):
            params: Dict[str, Any] = {
                "sportIds": SOCCER_SPORT_ID,
                "pageSize": page_size,
            }
            if next_key:
                params["paginationKey"] = next_key

            payload = self._request("GET", "/markets/active", params=params)
            data = payload.get("data", {})
            batch = data.get("markets", [])
            for item in batch:
                markets.append(SxMarket.from_api(item))

            next_key = data.get("nextKey")
            if not next_key or not batch:
                break

        return markets

    def get_orderbook_snapshot(
        self,
        market_hash: str,
        show_taker_perspective: bool = True,
    ) -> OrderBookSnapshot:
        """Fetch the live OBv3 orderbook snapshot for a single marketHash."""
        payload = self._request(
            "GET",
            "/orderbook-v3/snapshot/market",
            params={
                "marketHash": market_hash,
                "showTakerPerspective": str(show_taker_perspective).lower(),
            },
        )
        data = payload.get("data", {})

        def _parse_levels(items: List[Dict[str, Any]]) -> List[OrderBookLevel]:
            return [
                OrderBookLevel(
                    percentage_odds=int(lvl["percentageOdds"]),
                    size_base_units=int(lvl["size"]),
                )
                for lvl in items
            ]

        return OrderBookSnapshot(
            market_hash=data.get("marketHash", market_hash),
            outcome_one=_parse_levels(data.get("outcomeOne", [])),
            outcome_two=_parse_levels(data.get("outcomeTwo", [])),
            version=str(data.get("version", "")),
        )

    def build_signed_order(
        self,
        *,
        private_key: str,
        market_hash: str,
        stake_usdc: float,
        percentage_odds: int,
        is_betting_outcome_one: bool,
        expiry_seconds: int = 300,
        time_in_force: str = "IOC",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Construct and EIP-712 sign an SX.bet OBv3 order ready for POST /orders-v3.
        """
        meta = metadata or self.get_metadata()
        domain_meta = meta["domain"]
        active_asset = meta["activeAsset"]
        step_size = int(meta["oddsLadderStepSize"])
        min_bet_units = int(meta["limits"]["orderSizeMinimumBaseUnits"])

        bet_units = usdc_to_base_units(stake_usdc)
        if bet_units < min_bet_units:
            raise ValueError(
                f"Stake {stake_usdc} USDC ({bet_units} units) is below SX.bet minimum ({min_bet_units} units)."
            )

        valid_odds = round_down_percentage_odds(percentage_odds, step_size)
        if valid_odds <= 0 or valid_odds >= ODDS_SCALE:
            raise ValueError(f"Invalid percentageOdds after ladder rounding: {valid_odds}")

        acct = Account.from_key(private_key)
        salt_int = secrets.randbits(256)
        salt_hex = "0x" + salt_int.to_bytes(32, byteorder="big").hex()
        expiry = int(time.time()) + int(expiry_seconds)

        domain_data = {
            "name": domain_meta["name"],
            "version": str(domain_meta["version"]),
            "chainId": int(domain_meta["chainId"]),
            "verifyingContract": domain_meta["verifyingContract"],
        }

        message_data = {
            "marketHash": bytes.fromhex(market_hash[2:] if market_hash.startswith("0x") else market_hash),
            "baseToken": active_asset["baseToken"],
            "totalBetSize": bet_units,
            "percentageOdds": valid_odds,
            "salt": salt_int,
            "expiry": expiry,
            "maker": acct.address,
            "isMakerBettingOutcomeOne": bool(is_betting_outcome_one),
        }

        signable = encode_typed_data(
            domain_data=domain_data,
            message_types=OBV3_ORDER_TYPES,
            message_data=message_data,
        )
        signed = Account.sign_message(signable, private_key=private_key)
        sig_hex = signed.signature.hex()
        if not sig_hex.startswith("0x"):
            sig_hex = "0x" + sig_hex

        return {
            "marketHash": market_hash,
            "maker": acct.address,
            "totalBetSize": str(bet_units),
            "percentageOdds": str(valid_odds),
            "salt": salt_hex,
            "expiry": expiry,
            "baseToken": active_asset["baseToken"],
            "isMakerBettingOutcomeOne": bool(is_betting_outcome_one),
            "timeInForce": time_in_force,
            "orderSignature": sig_hex,
        }

    def submit_orders(
        self,
        signed_orders: List[Dict[str, Any]],
        wait_for_outcome: bool = True,
    ) -> Dict[str, Any]:
        """Submit signed OBv3 orders to POST /orders-v3."""
        if not signed_orders:
            raise ValueError("signed_orders cannot be empty.")
        return self._request(
            "POST",
            "/orders-v3",
            json_body={
                "waitForOutcome": wait_for_outcome,
                "orders": signed_orders,
            },
        )
