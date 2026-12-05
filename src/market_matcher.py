from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

from .models import BetSide, BetSignal, MarketCategory, MatchProfile, SxMarket


_TEAM_NOISE_RE = re.compile(r"\b(fc|cf|sc|ac|afc|ssc|cd|ud|sd|rc|club|de|calcio)\b", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_team_name(name: str) -> str:
    """Normalize team names for resilient matching between tactical profiles and SX.bet listings."""
    lowered = name.strip().lower()
    stripped = _TEAM_NOISE_RE.sub(" ", lowered)
    return _NON_ALNUM_RE.sub(" ", stripped).strip()


def _teams_match(profile_name: str, market_name: str) -> bool:
    a = normalize_team_name(profile_name)
    b = normalize_team_name(market_name)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if not tokens_a or not tokens_b:
        return False
    overlap = len(tokens_a & tokens_b)
    return overlap >= min(len(tokens_a), len(tokens_b))


def fixture_matches(profile: MatchProfile, market: SxMarket) -> bool:
    """Return True if an SX.bet market belongs to the MatchProfile's fixture."""
    if profile.event_id and market.event_id:
        return profile.event_id == market.event_id

    same_order = _teams_match(profile.home.name, market.team_one) and _teams_match(
        profile.away.name, market.team_two
    )
    swapped_order = _teams_match(profile.home.name, market.team_two) and _teams_match(
        profile.away.name, market.team_one
    )
    return same_order or swapped_order


def classify_market_category(market: SxMarket) -> Optional[MarketCategory]:
    """
    Identify whether an SX.bet Soccer Over/Under market is Goals, Corners, Yellow Cards, or Total Shots.
    """
    # Only consider Over/Under total markets
    o1 = market.outcome_one.lower()
    o2 = market.outcome_two.lower()
    if not (("over" in o1 and "under" in o2) or ("under" in o1 and "over" in o2)):
        return None

    searchable = " ".join(
        str(v)
        for v in (
            market.outcome_one,
            market.outcome_two,
            market.raw.get("group2", ""),
            market.raw.get("group3", ""),
            market.raw.get("marketName", ""),
            market.raw.get("label", ""),
            market.raw.get("typeLabel", ""),
        )
        if v
    ).lower()

    if "corner" in searchable:
        return MarketCategory.CORNERS
    if "yellow" in searchable or "card" in searchable or "booking" in searchable:
        return MarketCategory.YELLOW_CARDS
    if "shot" in searchable and "on target" not in searchable:
        return MarketCategory.SHOTS

    # SX.bet standard Soccer total goals market has type == 2 and outcomes "Over X.5" / "Under X.5"
    if market.market_type == 2:
        return MarketCategory.GOALS

    return None


@dataclass(frozen=True)
class MatchedMarket:
    signal: BetSignal
    market: SxMarket
    bet_outcome_one: bool  # True if backing outcomeOneName, False if backing outcomeTwoName

    @property
    def target_outcome_name(self) -> str:
        return self.market.outcome_one if self.bet_outcome_one else self.market.outcome_two


def find_matching_market(
    profile: MatchProfile,
    signal: BetSignal,
    active_markets: Iterable[SxMarket],
    line_tolerance: float = 1e-6,
) -> Optional[MatchedMarket]:
    """Find the active SX.bet market matching a given fixture and BetSignal."""
    candidates: List[MatchedMarket] = []

    for market in active_markets:
        if market.status.upper() != "ACTIVE":
            continue
        if not fixture_matches(profile, market):
            continue
        if market.line is None or abs(market.line - signal.line) > line_tolerance:
            continue
        if classify_market_category(market) != signal.category:
            continue

        o1 = market.outcome_one.lower()
        o2 = market.outcome_two.lower()
        side_word = signal.side.value  # "over" or "under"

        if side_word in o1 and side_word not in o2:
            bet_outcome_one = True
        elif side_word in o2 and side_word not in o1:
            bet_outcome_one = False
        else:
            continue

        candidates.append(
            MatchedMarket(
                signal=signal,
                market=market,
                bet_outcome_one=bet_outcome_one,
            )
        )

    if not candidates:
        return None

    # Prefer markets flagged as mainLine or having volume
    candidates.sort(
        key=lambda c: (
            bool(c.market.raw.get("hasVolume", False)),
            bool(c.market.raw.get("mainLine", False)),
        ),
        reverse=True,
    )
    return candidates[0]
