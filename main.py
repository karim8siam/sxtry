#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List

from src.bot import FootballBettingBot
from src.config import BotConfig, compute_dynamic_stake
from src.market_matcher import classify_market_category
from src.models import MatchProfile, Tactic, TeamSetup
from src.rules import evaluate_match
from src.sxbet_client import SxBetClient


DEFAULT_MATCHES_FILE = Path(__file__).resolve().parent / "config" / "matches.json"


def load_matches(path: Path) -> List[MatchProfile]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"{path} must contain a JSON array of match objects.")
    return [MatchProfile.from_dict(item) for item in raw]


def cmd_check_account(args: argparse.Namespace) -> int:
    cfg = BotConfig.from_env()
    client = SxBetClient(api_key=cfg.api_key, base_url=cfg.base_url)

    address = client.get_account_address()
    balances = client.get_balance()
    bal_summary = client.get_balance_summary_usdc()
    running = client.count_running_bets()
    meta = client.get_metadata()
    next_stake = compute_dynamic_stake(
        total_balance_usdc=bal_summary["total"],
        bankroll_pct=cfg.stake_bankroll_pct,
        min_stake_usdc=cfg.min_stake_usdc,
    )

    print("=== SX.bet OBv3 Account Check ===")
    print(f"Base URL        : {cfg.base_url}")
    print(f"Chain ID        : {meta['chainId']}")
    print(f"Account Address : {address}")
    print(f"Active Asset    : {meta['activeAsset']['symbol']} ({meta['activeAsset']['baseToken']})")
    print(f"Min Order Size  : {meta['limits']['orderSizeMinimum']} {meta['activeAsset']['symbol']}")
    print(f"Odds Step Size  : {meta['oddsLadderStepSize']}")
    print(f"Stake Rule      : {cfg.stake_bankroll_pct*100:.0f}% of total balance (min {cfg.min_stake_usdc:.2f} USDC)")
    print(f"Total Balance   : {bal_summary['total']:.2f} USDC (Available: {bal_summary['available']:.2f} | Escrowed: {bal_summary['escrowed']:.2f})")
    print(f"Next Bet Stake  : {next_stake:.2f} USDC")
    print(f"Max Running Bets: {cfg.max_concurrent_bets} (currently running: {running})")
    print(f"Dry Run Default : {cfg.dry_run}")
    if not balances:
        print("V3 Balances     : [] (no deposited V3 funds)")
    else:
        print("V3 Balances     :")
        for b in balances:
            avail = int(b.get("availableAmount", 0)) / 10**6
            escrowed = int(b.get("escrowedAmount", 0)) / 10**6
            print(f"  - Available: {avail:.2f} USDC | Escrowed: {escrowed:.2f} USDC | Wallet: {b.get('wallet')}")
    return 0


def cmd_list_markets(args: argparse.Namespace) -> int:
    cfg = BotConfig.from_env()
    client = SxBetClient(api_key=cfg.api_key, base_url=cfg.base_url)
    markets = client.get_active_soccer_markets(max_pages=args.pages)

    query = (args.query or "").strip().lower()
    shown = 0
    print(f"Fetched {len(markets)} active Soccer (sportId=5) markets:")
    for m in markets:
        cat = classify_market_category(m)
        if args.totals_only and cat is None:
            continue
        haystack = f"{m.league_label} {m.team_one} {m.team_two} {m.outcome_one}".lower()
        if query and query not in haystack:
            continue

        cat_str = cat.value if cat else f"type:{m.market_type}"
        print(
            f"  [{cat_str:12s}] {m.league_label} | {m.team_one} vs {m.team_two} | "
            f"{m.outcome_one} / {m.outcome_two} (line={m.line}) | {m.market_hash}"
        )
        shown += 1
        if shown >= args.limit:
            break

    if shown == 0:
        print("  (no markets matched filter)")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    if args.home and args.away:
        matches = [
            MatchProfile(
                home=TeamSetup(
                    name=args.home,
                    tactic=Tactic.parse(args.home_tactic),
                    formation=args.home_formation,
                ),
                away=TeamSetup(
                    name=args.away,
                    tactic=Tactic.parse(args.away_tactic),
                    formation=args.away_formation,
                ),
            )
        ]
    else:
        matches = load_matches(Path(args.matches))

    for match in matches:
        print(
            f"\nMatch: {match.home.name} ({match.home.formation}, {match.home.tactic.value}) "
            f"vs {match.away.name} ({match.away.formation}, {match.away.tactic.value})"
        )
        signals = evaluate_match(match)
        if not signals:
            print("  -> No strategy rules triggered.")
            continue
        for sig in signals:
            print(f"  -> [Rule {sig.rule_id}] BET: {sig.label} ({sig.reason})")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = BotConfig.from_env()
    if args.live:
        cfg = BotConfig(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            private_key=cfg.private_key,
            dry_run=False,
            min_stake_usdc=cfg.min_stake_usdc,
            stake_bankroll_pct=cfg.stake_bankroll_pct,
            max_concurrent_bets=cfg.max_concurrent_bets,
            min_decimal_odds=cfg.min_decimal_odds,
            max_decimal_odds=cfg.max_decimal_odds,
            order_expiry_seconds=cfg.order_expiry_seconds,
            time_in_force=cfg.time_in_force,
        )

    matches = load_matches(Path(args.matches))
    bot = FootballBettingBot(config=cfg)
    mode = "LIVE" if not cfg.dry_run else "DRY_RUN"
    print(f"Running SX.bet Football Bot in {mode} mode for {len(matches)} match(es)...")

    reports = bot.run_for_matches(matches, max_market_pages=args.pages)
    if not reports:
        print("No strategy rules triggered across configured matches.")
        return 0

    for rep in reports:
        print(
            f"\n[{rep.status}] {rep.match.home.name} vs {rep.match.away.name} | "
            f"Rule {rep.signal.rule_id}: {rep.signal.label}"
        )
        print(f"  Reason : {rep.signal.reason}")
        print(f"  Detail : {rep.detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="SX.bet Soccer Tactical & Formation 5-Point Betting Bot (OBv3)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check-account", help="Verify API key, balances, and OBv3 metadata")
    p_check.set_defaults(func=cmd_check_account)

    p_list = sub.add_parser("list-markets", help="List active SX.bet Soccer markets (all leagues)")
    p_list.add_argument("--pages", type=int, default=40, help="Max API pages to fetch (100/page)")
    p_list.add_argument("--limit", type=int, default=50, help="Max rows to display")
    p_list.add_argument("--query", type=str, default="", help="Filter by team/league keyword")
    p_list.add_argument("--totals-only", action="store_true", help="Only show Over/Under total markets")
    p_list.set_defaults(func=cmd_list_markets)

    p_analyze = sub.add_parser("analyze", help="Evaluate the 5 rules offline (no API call)")
    p_analyze.add_argument("--matches", type=str, default=str(DEFAULT_MATCHES_FILE))
    p_analyze.add_argument("--home", type=str)
    p_analyze.add_argument("--away", type=str)
    p_analyze.add_argument("--home-tactic", type=str)
    p_analyze.add_argument("--away-tactic", type=str)
    p_analyze.add_argument("--home-formation", type=str)
    p_analyze.add_argument("--away-formation", type=str)
    p_analyze.set_defaults(func=cmd_analyze)

    p_run = sub.add_parser("run", help="Match signals to live SX.bet markets & execute/simulate")
    p_run.add_argument("--matches", type=str, default=str(DEFAULT_MATCHES_FILE))
    p_run.add_argument("--pages", type=int, default=40, help="Max SX.bet market pages to scan (all leagues)")
    p_run.add_argument("--live", action="store_true", help="Place real OBv3 orders (requires SXBET_PRIVATE_KEY)")
    p_run.set_defaults(func=cmd_run)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
