from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .config import BotConfig, compute_dynamic_stake
from .market_matcher import MatchedMarket, find_matching_market
from .models import BetSignal, MatchProfile, OrderBookLevel, SxMarket
from .rules import evaluate_match
from .sxbet_client import SxBetClient


@dataclass
class ExecutionReport:
    match: MatchProfile
    signal: BetSignal
    status: str  # DRY_RUN | PLACED | MARKET_UNAVAILABLE | NO_LIQUIDITY | ODDS_OUT_OF_RANGE | BLOCKED
    detail: str
    matched_market: Optional[MatchedMarket] = None
    best_level: Optional[OrderBookLevel] = None
    stake_usdc: float = 0.0
    api_response: Optional[Dict[str, Any]] = None


class FootballBettingBot:
    """
    End-to-end orchestrator connecting:
      1. Match tactical & formation profiles
      2. 5-Point Football Strategy Engine
      3. SX.bet Soccer market discovery & OBv3 orderbook pricing
      4. Safe Dry-Run / Live OBv3 EIP-712 order execution
    """

    def __init__(self, config: BotConfig, client: Optional[SxBetClient] = None) -> None:
        self.config = config
        self.client = client or SxBetClient(api_key=config.api_key, base_url=config.base_url)

    def run_for_matches(
        self,
        matches: List[MatchProfile],
        max_market_pages: int = 40,
    ) -> List[ExecutionReport]:
        reports: List[ExecutionReport] = []

        # Guard 1: Enforce max concurrent running bets (default: 1 bet at a time, none while one is running)
        running_bets = self.client.count_running_bets()
        if running_bets >= self.config.max_concurrent_bets:
            for match in matches:
                for signal in evaluate_match(match):
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="BLOCKED_RUNNING_BET",
                            detail=(
                                f"Blocked: {running_bets} bet/order is already running on SX.bet "
                                f"(limit: {self.config.max_concurrent_bets} at a time)."
                            ),
                            stake_usdc=0.0,
                        )
                    )
            return reports

        # Compute dynamic stake: 10% of total balance, floored at 1.00 USDC
        bal_summary = self.client.get_balance_summary_usdc()
        dynamic_stake = compute_dynamic_stake(
            total_balance_usdc=bal_summary["total"],
            bankroll_pct=self.config.stake_bankroll_pct,
            min_stake_usdc=self.config.min_stake_usdc,
        )

        active_markets: List[SxMarket] = self.client.get_active_soccer_markets(
            max_pages=max_market_pages
        )
        metadata: Optional[Dict[str, Any]] = None
        bets_placed_this_run = 0

        for match in matches:
            signals = evaluate_match(match)
            if not signals:
                continue

            stake_usdc = match.stake_usdc if match.stake_usdc is not None else dynamic_stake

            for signal in signals:
                # Guard 2: Hard stake cap = max(1.00 USDC, 10% of total balance)
                if stake_usdc > dynamic_stake:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="BLOCKED_STAKE_CAP",
                            detail=(
                                f"Blocked: Requested stake {stake_usdc:.2f} USDC exceeds 10% dynamic cap "
                                f"of {dynamic_stake:.2f} USDC (total balance: {bal_summary['total']:.2f} USDC)."
                            ),
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                if stake_usdc < self.config.min_stake_usdc:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="BLOCKED_STAKE_MIN",
                            detail=(
                                f"Blocked: Requested stake {stake_usdc:.2f} USDC is below minimum "
                                f"{self.config.min_stake_usdc:.2f} USDC."
                            ),
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                if bal_summary["available"] < stake_usdc and not self.config.dry_run:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="INSUFFICIENT_BALANCE",
                            detail=(
                                f"Blocked: Available balance {bal_summary['available']:.2f} USDC "
                                f"is below required stake {stake_usdc:.2f} USDC."
                            ),
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                # Guard 3: Never place more than max_concurrent_bets in a single run
                if (running_bets + bets_placed_this_run) >= self.config.max_concurrent_bets:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="BLOCKED_RUNNING_BET",
                            detail=(
                                f"Skipped: Already placed {bets_placed_this_run} bet in this run "
                                f"(limit: {self.config.max_concurrent_bets} bet at a time)."
                            ),
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                matched = find_matching_market(match, signal, active_markets)
                if matched is None:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="MARKET_UNAVAILABLE",
                            detail=(
                                f"No active SX.bet Soccer market found for "
                                f"{match.home.name} vs {match.away.name} ({signal.label})."
                            ),
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                snapshot = self.client.get_orderbook_snapshot(
                    matched.market.market_hash,
                    show_taker_perspective=True,
                )
                best = snapshot.best_level(matched.bet_outcome_one)
                if best is None:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="NO_LIQUIDITY",
                            detail=(
                                f"Market {matched.market.market_hash} ({matched.target_outcome_name}) "
                                f"currently has no open orderbook liquidity."
                            ),
                            matched_market=matched,
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                if not (self.config.min_decimal_odds <= best.decimal_odds <= self.config.max_decimal_odds):
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="ODDS_OUT_OF_RANGE",
                            detail=(
                                f"Best odds {best.decimal_odds:.3f} outside configured bounds "
                                f"[{self.config.min_decimal_odds:.2f}, {self.config.max_decimal_odds:.2f}]."
                            ),
                            matched_market=matched,
                            best_level=best,
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                if self.config.dry_run:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="DRY_RUN",
                            detail=(
                                f"[DRY RUN] Would bet {stake_usdc:.2f} USDC on "
                                f"'{matched.target_outcome_name}' @ {best.decimal_odds:.3f} "
                                f"(available liquidity: {best.size_usdc:.2f} USDC, "
                                f"marketHash={matched.market.market_hash})."
                            ),
                            matched_market=matched,
                            best_level=best,
                            stake_usdc=stake_usdc,
                        )
                    )
                    bets_placed_this_run += 1
                    continue

                if not self.config.private_key:
                    reports.append(
                        ExecutionReport(
                            match=match,
                            signal=signal,
                            status="BLOCKED",
                            detail=(
                                "Live mode enabled, but SXBET_PRIVATE_KEY is not set. "
                                "OBv3 requires EIP-712 wallet signing to submit orders."
                            ),
                            matched_market=matched,
                            best_level=best,
                            stake_usdc=stake_usdc,
                        )
                    )
                    continue

                if metadata is None:
                    metadata = self.client.get_metadata()

                signed_order = self.client.build_signed_order(
                    private_key=self.config.private_key,
                    market_hash=matched.market.market_hash,
                    stake_usdc=stake_usdc,
                    percentage_odds=best.percentage_odds,
                    is_betting_outcome_one=matched.bet_outcome_one,
                    expiry_seconds=self.config.order_expiry_seconds,
                    time_in_force=self.config.time_in_force,
                    metadata=metadata,
                )
                api_resp = self.client.submit_orders([signed_order], wait_for_outcome=True)
                bets_placed_this_run += 1
                reports.append(
                    ExecutionReport(
                        match=match,
                        signal=signal,
                        status="PLACED",
                        detail=(
                            f"Submitted {stake_usdc:.2f} USDC on '{matched.target_outcome_name}' "
                            f"@ {best.decimal_odds:.3f}."
                        ),
                        matched_market=matched,
                        best_level=best,
                        stake_usdc=stake_usdc,
                        api_response=api_resp,
                    )
                )

        return reports
