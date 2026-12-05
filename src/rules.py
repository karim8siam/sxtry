from __future__ import annotations

from typing import List, Set

from .models import BetSide, BetSignal, MarketCategory, MatchProfile, Tactic


def _has_tactic_matchup(match: MatchProfile, tactic_a: Tactic, tactic_b: Tactic) -> bool:
    """Symmetric check: returns True if the two teams play (tactic_a vs tactic_b) in either order."""
    pair: Set[Tactic] = {match.home.tactic, match.away.tactic}
    if tactic_a == tactic_b:
        return match.home.tactic == tactic_a and match.away.tactic == tactic_b
    return pair == {tactic_a, tactic_b}


def _has_formation_matchup(match: MatchProfile, formation_a: str, formation_b: str) -> bool:
    """Symmetric check: returns True if the two teams play (formation_a vs formation_b) in either order."""
    if formation_a == formation_b:
        return match.home.formation == formation_a and match.away.formation == formation_b
    return {match.home.formation, match.away.formation} == {formation_a, formation_b}


def evaluate_match(match: MatchProfile) -> List[BetSignal]:
    """
    Evaluate all 5 football tactical & formation rules against a match profile.
    All matching rules are returned (multiple bets can trigger on a single match).

    Rules:
      1. 3-3-4 vs 3-3-4                       -> Over 8.5 Corners
      2. 3-3-4 vs 3-3-4                       -> Over 3.5 Yellow Cards
      3. Possession vs Quick Counter          -> Over 2.5 Goals
      4. Possession vs Quick Counter          -> Over 22.5 Total Shots
      5. Long Ball Counter vs Out Wide        -> Over 9.5 Corners
    """
    signals: List[BetSignal] = []

    # Point 1 & Point 2: Formation 3-3-4 vs 3-3-4
    if _has_formation_matchup(match, "3-3-4", "3-3-4"):
        signals.append(
            BetSignal(
                rule_id=1,
                rule_name="3-3-4 vs 3-3-4 Corners",
                category=MarketCategory.CORNERS,
                side=BetSide.OVER,
                line=8.5,
                reason=f"Formation matchup {match.home.formation} vs {match.away.formation}",
            )
        )
        signals.append(
            BetSignal(
                rule_id=2,
                rule_name="3-3-4 vs 3-3-4 Yellow Cards",
                category=MarketCategory.YELLOW_CARDS,
                side=BetSide.OVER,
                line=3.5,
                reason=f"Formation matchup {match.home.formation} vs {match.away.formation}",
            )
        )

    # Point 3 & Point 4: Possession vs Quick Counter
    if _has_tactic_matchup(match, Tactic.POSSESSION, Tactic.QUICK_COUNTER):
        signals.append(
            BetSignal(
                rule_id=3,
                rule_name="Possession vs Quick Counter Goals",
                category=MarketCategory.GOALS,
                side=BetSide.OVER,
                line=2.5,
                reason=f"Tactic matchup {match.home.tactic.value} vs {match.away.tactic.value}",
            )
        )
        signals.append(
            BetSignal(
                rule_id=4,
                rule_name="Possession vs Quick Counter Shots",
                category=MarketCategory.SHOTS,
                side=BetSide.OVER,
                line=22.5,
                reason=f"Tactic matchup {match.home.tactic.value} vs {match.away.tactic.value}",
            )
        )

    # Point 5: Long Ball Counter vs Out Wide
    if _has_tactic_matchup(match, Tactic.LONG_BALL_COUNTER, Tactic.OUT_WIDE):
        signals.append(
            BetSignal(
                rule_id=5,
                rule_name="Long Ball Counter vs Out Wide Corners",
                category=MarketCategory.CORNERS,
                side=BetSide.OVER,
                line=9.5,
                reason=f"Tactic matchup {match.home.tactic.value} vs {match.away.tactic.value}",
            )
        )

    return signals
