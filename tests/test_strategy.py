from __future__ import annotations

import unittest

from eth_account import Account

from src.bot import FootballBettingBot
from src.config import BotConfig, compute_dynamic_stake
from src.market_matcher import classify_market_category, find_matching_market
from src.models import (
    BetSide,
    MarketCategory,
    MatchProfile,
    OrderBookLevel,
    OrderBookSnapshot,
    SOCCER_SPORT_ID,
    SxMarket,
    Tactic,
    TeamSetup,
    normalize_formation,
)
from src.rules import evaluate_match
from src.sxbet_client import (
    SxBetClient,
    decimal_odds_to_percentage_odds,
    round_down_percentage_odds,
)


class TestTacticsAndFormations(unittest.TestCase):
    def test_formation_normalization(self) -> None:
        self.assertEqual(normalize_formation("334"), "3-3-4")
        self.assertEqual(normalize_formation("3-3-4"), "3-3-4")
        self.assertEqual(normalize_formation("442"), "4-4-2")
        self.assertEqual(normalize_formation("4 2 3 1"), "4-2-3-1")
        with self.assertRaises(ValueError):
            normalize_formation("4-4-4")  # Sums to 12 outfield players

    def test_tactic_aliases(self) -> None:
        self.assertEqual(Tactic.parse("possasasion"), Tactic.POSSESSION)
        self.assertEqual(Tactic.parse("possesion"), Tactic.POSSESSION)
        self.assertEqual(Tactic.parse("quick counter"), Tactic.QUICK_COUNTER)
        self.assertEqual(Tactic.parse("long ball counter"), Tactic.LONG_BALL_COUNTER)
        self.assertEqual(Tactic.parse("out ward"), Tactic.OUT_WIDE)
        self.assertEqual(Tactic.parse("Out Wide"), Tactic.OUT_WIDE)


class TestFivePointRules(unittest.TestCase):
    def test_points_1_and_2_334_vs_334(self) -> None:
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.LONG_BALL, "334"),
            away=TeamSetup("Team B", Tactic.LONG_BALL, "3-3-4"),
        )
        signals = evaluate_match(match)
        self.assertEqual(len(signals), 2)
        self.assertEqual(signals[0].rule_id, 1)
        self.assertEqual(signals[0].category, MarketCategory.CORNERS)
        self.assertEqual(signals[0].side, BetSide.OVER)
        self.assertEqual(signals[0].line, 8.5)

        self.assertEqual(signals[1].rule_id, 2)
        self.assertEqual(signals[1].category, MarketCategory.YELLOW_CARDS)
        self.assertEqual(signals[1].side, BetSide.OVER)
        self.assertEqual(signals[1].line, 3.5)

    def test_points_3_and_4_possession_vs_quick_counter_symmetric(self) -> None:
        # Both orders should trigger Rules 3 & 4
        for home_t, away_t in [
            (Tactic.POSSESSION, Tactic.QUICK_COUNTER),
            (Tactic.QUICK_COUNTER, Tactic.POSSESSION),
        ]:
            match = MatchProfile(
                home=TeamSetup("Team A", home_t, "4-3-3"),
                away=TeamSetup("Team B", away_t, "4-4-2"),
            )
            signals = evaluate_match(match)
            self.assertEqual([s.rule_id for s in signals], [3, 4])
            self.assertEqual(signals[0].category, MarketCategory.GOALS)
            self.assertEqual(signals[0].line, 2.5)
            self.assertEqual(signals[1].category, MarketCategory.SHOTS)
            self.assertEqual(signals[1].line, 22.5)

    def test_point_5_long_ball_counter_vs_out_wide_symmetric(self) -> None:
        for home_t, away_t in [
            (Tactic.LONG_BALL_COUNTER, Tactic.OUT_WIDE),
            (Tactic.OUT_WIDE, Tactic.LONG_BALL_COUNTER),
        ]:
            match = MatchProfile(
                home=TeamSetup("Team A", home_t, "4-4-2"),
                away=TeamSetup("Team B", away_t, "4-2-3-1"),
            )
            signals = evaluate_match(match)
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0].rule_id, 5)
            self.assertEqual(signals[0].category, MarketCategory.CORNERS)
            self.assertEqual(signals[0].line, 9.5)

    def test_combined_rules_trigger_together(self) -> None:
        # 3-3-4 vs 3-3-4 AND Possession vs Quick Counter -> Rules 1, 2, 3, 4
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.POSSESSION, "334"),
            away=TeamSetup("Team B", Tactic.QUICK_COUNTER, "334"),
        )
        signals = evaluate_match(match)
        self.assertEqual([s.rule_id for s in signals], [1, 2, 3, 4])

    def test_no_rules_triggered(self) -> None:
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.POSSESSION, "4-4-2"),
            away=TeamSetup("Team B", Tactic.POSSESSION, "4-3-3"),
        )
        self.assertEqual(evaluate_match(match), [])


class TestMarketMatcherAndSigning(unittest.TestCase):
    def _sample_market(self, **overrides) -> SxMarket:
        base = {
            "marketHash": "0x" + "ab" * 32,
            "sportXeventId": "L999",
            "sportId": SOCCER_SPORT_ID,
            "leagueLabel": "Coppa Italia",
            "teamOneName": "Juventus",
            "teamTwoName": "Sassuolo Calcio",
            "type": 2,
            "outcomeOneName": "Over 2.5",
            "outcomeTwoName": "Under 2.5",
            "line": 2.5,
            "gameTime": 1796500000,
            "status": "ACTIVE",
        }
        base.update(overrides)
        return SxMarket.from_api(base)

    def test_classify_and_match_goals_and_props(self) -> None:
        goals_mkt = self._sample_market()
        corners_mkt = self._sample_market(
            marketHash="0x" + "cd" * 32,
            type=99,
            outcomeOneName="Over 8.5 Corners",
            outcomeTwoName="Under 8.5 Corners",
            line=8.5,
        )
        cards_mkt = self._sample_market(
            marketHash="0x" + "ef" * 32,
            type=98,
            outcomeOneName="Over 3.5 Yellow Cards",
            outcomeTwoName="Under 3.5 Yellow Cards",
            line=3.5,
        )
        shots_mkt = self._sample_market(
            marketHash="0x" + "12" * 32,
            type=97,
            outcomeOneName="Over 22.5 Shots",
            outcomeTwoName="Under 22.5 Shots",
            line=22.5,
        )

        self.assertEqual(classify_market_category(goals_mkt), MarketCategory.GOALS)
        self.assertEqual(classify_market_category(corners_mkt), MarketCategory.CORNERS)
        self.assertEqual(classify_market_category(cards_mkt), MarketCategory.YELLOW_CARDS)
        self.assertEqual(classify_market_category(shots_mkt), MarketCategory.SHOTS)

        match = MatchProfile(
            home=TeamSetup("Juventus FC", Tactic.POSSESSION, "3-3-4"),
            away=TeamSetup("Sassuolo", Tactic.QUICK_COUNTER, "3-3-4"),
        )
        signals = evaluate_match(match)
        active = [goals_mkt, corners_mkt, cards_mkt, shots_mkt]
        matched = [find_matching_market(match, s, active) for s in signals]
        self.assertTrue(all(m is not None for m in matched))
        self.assertTrue(all(m.bet_outcome_one for m in matched if m is not None))

    def test_obv3_odds_ladder_and_eip712_signing(self) -> None:
        # 2.00 decimal odds = 50% = 50 * 10^18; step = 125 * 10^15 = 0.125%
        self.assertEqual(decimal_odds_to_percentage_odds(2.0, 125), 50_000_000_000_000_000_000)
        # 49.1% rounds down to 49.0%
        self.assertEqual(
            round_down_percentage_odds(49_100_000_000_000_000_000, 125),
            49_000_000_000_000_000_000,
        )

        # Verify EIP-712 signing with an ephemeral test key
        test_acct = Account.create()
        client = SxBetClient(api_key="dummy")
        fake_meta = {
            "chainId": 4162,
            "domain": {
                "name": "OBv3 Escrow",
                "version": "1",
                "chainId": 4162,
                "verifyingContract": "0x890482680C3a0116aBB003B17e7D694D13a6c1eB",
            },
            "activeAsset": {
                "symbol": "USDC",
                "baseToken": "0x6629Ce1Cf35Cc1329ebB4F63202F3f197b3F050B",
                "escrowAddress": "0x890482680C3a0116aBB003B17e7D694D13a6c1eB",
                "decimals": 6,
            },
            "oddsLadderStepSize": 125,
            "limits": {"orderSizeMinimumBaseUnits": "1000000"},
        }
        order = client.build_signed_order(
            private_key=test_acct.key.hex(),
            market_hash="0x" + "11" * 32,
            stake_usdc=2.0,
            percentage_odds=50_000_000_000_000_000_000,
            is_betting_outcome_one=True,
            metadata=fake_meta,
        )
        self.assertEqual(order["maker"], test_acct.address)
        self.assertEqual(order["totalBetSize"], "2000000")
        self.assertEqual(order["percentageOdds"], "50000000000000000000")
        self.assertTrue(order["orderSignature"].startswith("0x"))
        self.assertEqual(len(order["orderSignature"]), 132)


class _StubClient:
    def __init__(self, running_bets: int, markets: list, total_balance: float = 8.87) -> None:
        self._running_bets = running_bets
        self._markets = markets
        self._total_balance = total_balance

    def count_running_bets(self) -> int:
        return self._running_bets

    def get_balance_summary_usdc(self):
        return {"available": self._total_balance, "escrowed": 0.0, "total": self._total_balance}

    def get_active_soccer_markets(self, max_pages: int = 40):
        return self._markets

    def get_orderbook_snapshot(self, market_hash: str, show_taker_perspective: bool = True):
        return OrderBookSnapshot(
            market_hash=market_hash,
            outcome_one=[OrderBookLevel(percentage_odds=50_000_000_000_000_000_000, size_base_units=10_000_000)],
            outcome_two=[],
        )


class TestRiskGuards(unittest.TestCase):
    def _goals_market(self, home: str, away: str, mhash: str) -> SxMarket:
        return SxMarket.from_api(
            {
                "marketHash": mhash,
                "sportXeventId": mhash[-6:],
                "sportId": SOCCER_SPORT_ID,
                "leagueLabel": "Test League",
                "teamOneName": home,
                "teamTwoName": away,
                "type": 2,
                "outcomeOneName": "Over 2.5",
                "outcomeTwoName": "Under 2.5",
                "line": 2.5,
                "gameTime": 1796500000,
                "status": "ACTIVE",
            }
        )

    def test_dynamic_10pct_stake_with_1_usdc_floor(self) -> None:
        self.assertEqual(compute_dynamic_stake(8.87), 1.00)
        self.assertEqual(compute_dynamic_stake(10.00), 1.00)
        self.assertEqual(compute_dynamic_stake(12.00), 1.20)
        self.assertEqual(compute_dynamic_stake(25.50), 2.55)

    def test_uses_dynamic_12_usdc_balance_stake_1_20(self) -> None:
        cfg = BotConfig(api_key="k", dry_run=True, min_stake_usdc=1.0, stake_bankroll_pct=0.10, max_concurrent_bets=1)
        mkt = self._goals_market("Team A", "Team B", "0x" + "aa" * 32)
        bot = FootballBettingBot(cfg, client=_StubClient(running_bets=0, markets=[mkt], total_balance=12.0))
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.POSSESSION, "4-3-3"),
            away=TeamSetup("Team B", Tactic.QUICK_COUNTER, "4-4-2"),
        )
        reports = bot.run_for_matches([match])
        dry = [r for r in reports if r.status == "DRY_RUN"]
        self.assertEqual(len(dry), 1)
        self.assertEqual(dry[0].stake_usdc, 1.20)

    def test_blocks_when_bet_already_running(self) -> None:
        cfg = BotConfig(api_key="k", dry_run=True, min_stake_usdc=1.0, stake_bankroll_pct=0.10, max_concurrent_bets=1)
        bot = FootballBettingBot(cfg, client=_StubClient(running_bets=1, markets=[]))
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.POSSESSION, "4-3-3"),
            away=TeamSetup("Team B", Tactic.QUICK_COUNTER, "4-4-2"),
            stake_usdc=1.0,
        )
        reports = bot.run_for_matches([match])
        self.assertTrue(all(r.status == "BLOCKED_RUNNING_BET" for r in reports))

    def test_blocks_stake_over_dynamic_cap(self) -> None:
        cfg = BotConfig(api_key="k", dry_run=True, min_stake_usdc=1.0, stake_bankroll_pct=0.10, max_concurrent_bets=1)
        mkt = self._goals_market("Team A", "Team B", "0x" + "aa" * 32)
        bot = FootballBettingBot(cfg, client=_StubClient(running_bets=0, markets=[mkt], total_balance=12.0))
        match = MatchProfile(
            home=TeamSetup("Team A", Tactic.POSSESSION, "4-3-3"),
            away=TeamSetup("Team B", Tactic.QUICK_COUNTER, "4-4-2"),
            stake_usdc=2.0,  # Cap is 1.20 on 12.00 balance
        )
        reports = bot.run_for_matches([match])
        self.assertTrue(all(r.status == "BLOCKED_STAKE_CAP" for r in reports))

    def test_enforces_only_one_bet_at_a_time_across_matches(self) -> None:
        cfg = BotConfig(api_key="k", dry_run=True, min_stake_usdc=1.0, stake_bankroll_pct=0.10, max_concurrent_bets=1)
        m1 = self._goals_market("Team A", "Team B", "0x" + "aa" * 32)
        m2 = self._goals_market("Team C", "Team D", "0x" + "bb" * 32)
        bot = FootballBettingBot(cfg, client=_StubClient(running_bets=0, markets=[m1, m2], total_balance=8.87))
        matches = [
            MatchProfile(TeamSetup("Team A", Tactic.POSSESSION, "4-3-3"), TeamSetup("Team B", Tactic.QUICK_COUNTER, "4-4-2")),
            MatchProfile(TeamSetup("Team C", Tactic.POSSESSION, "4-3-3"), TeamSetup("Team D", Tactic.QUICK_COUNTER, "4-4-2")),
        ]
        reports = bot.run_for_matches(matches)
        placed_or_dry = [r for r in reports if r.status in {"DRY_RUN", "PLACED"}]
        self.assertEqual(len(placed_or_dry), 1)
        self.assertEqual(placed_or_dry[0].match.home.name, "Team A")
        self.assertEqual(placed_or_dry[0].stake_usdc, 1.00)


if __name__ == "__main__":
    unittest.main()
