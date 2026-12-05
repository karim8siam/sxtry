from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from a .env file into os.environ (without overwriting existing vars)."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


DEFAULT_SXBET_API_KEY = "vVzlPWawSieQtqLRiaDzdbPFLLKnNCTnfKhBjADQKNwgWEgOZskAsAPCtdXwcqqc"


def compute_dynamic_stake(
    total_balance_usdc: float,
    bankroll_pct: float = 0.10,
    min_stake_usdc: float = 1.0,
) -> float:
    """
    Compute stake as `bankroll_pct` (default 10%) of total account balance,
    floored at `min_stake_usdc` (default 1.00 USDC).

    Examples (10%, min 1.00):
      -  8.87 USDC -> 1.00 USDC (10% = 0.89 < 1.00)
      - 10.00 USDC -> 1.00 USDC
      - 12.00 USDC -> 1.20 USDC
      - 25.50 USDC -> 2.55 USDC
    """
    pct_stake = round(max(0.0, total_balance_usdc) * bankroll_pct, 2)
    return max(min_stake_usdc, pct_stake)


@dataclass(frozen=True)
class BotConfig:
    api_key: str = DEFAULT_SXBET_API_KEY
    base_url: str = "https://api.sx.bet"
    private_key: Optional[str] = None
    dry_run: bool = True
    min_stake_usdc: float = 1.0
    stake_bankroll_pct: float = 0.10
    max_concurrent_bets: int = 1
    min_decimal_odds: float = 1.40
    max_decimal_odds: float = 5.00
    order_expiry_seconds: int = 300
    time_in_force: str = "IOC"

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "BotConfig":
        target = env_file or (Path(__file__).resolve().parent.parent / ".env")
        load_dotenv(target)

        api_key = os.environ.get("SXBET_API_KEY", "").strip() or DEFAULT_SXBET_API_KEY
        private_key = os.environ.get("SXBET_PRIVATE_KEY", "").strip() or None
        dry_run = os.environ.get("DRY_RUN", "true").strip().lower() not in {"false", "0", "no"}

        return cls(
            api_key=api_key,
            base_url=os.environ.get("SXBET_BASE_URL", "https://api.sx.bet").rstrip("/"),
            private_key=private_key,
            dry_run=dry_run,
            min_stake_usdc=float(os.environ.get("MIN_STAKE_USDC", "1.0")),
            stake_bankroll_pct=float(os.environ.get("STAKE_BANKROLL_PCT", "0.10")),
            max_concurrent_bets=int(os.environ.get("MAX_CONCURRENT_BETS", "1")),
            min_decimal_odds=float(os.environ.get("MIN_DECIMAL_ODDS", "1.40")),
            max_decimal_odds=float(os.environ.get("MAX_DECIMAL_ODDS", "5.00")),
            order_expiry_seconds=int(os.environ.get("ORDER_EXPIRY_SECONDS", "300")),
            time_in_force=os.environ.get("TIME_IN_FORCE", "IOC").strip().upper(),
        )
