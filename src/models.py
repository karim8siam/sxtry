from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


SOCCER_SPORT_ID = 5


class Tactic(str, Enum):
    """Core football tactical playstyles."""

    POSSESSION = "possession"
    QUICK_COUNTER = "quick_counter"
    LONG_BALL_COUNTER = "long_ball_counter"
    OUT_WIDE = "out_wide"
    LONG_BALL = "long_ball"

    @classmethod
    def parse(cls, value: str) -> "Tactic":
        cleaned = re.sub(r"[\s\-_]+", " ", value.strip().lower())
        aliases = {
            "possession": cls.POSSESSION,
            "possesion": cls.POSSESSION,
            "possasasion": cls.POSSESSION,
            "pos": cls.POSSESSION,
            "quick counter": cls.QUICK_COUNTER,
            "qc": cls.QUICK_COUNTER,
            "long ball counter": cls.LONG_BALL_COUNTER,
            "lbc": cls.LONG_BALL_COUNTER,
            "out wide": cls.OUT_WIDE,
            "out ward": cls.OUT_WIDE,
            "outward": cls.OUT_WIDE,
            "ow": cls.OUT_WIDE,
            "long ball": cls.LONG_BALL,
            "lb": cls.LONG_BALL,
        }
        if cleaned in aliases:
            return aliases[cleaned]
        raise ValueError(
            f"Unknown tactic {value!r}. Supported: {[t.value for t in cls]}"
        )


def normalize_formation(raw: str) -> str:
    """Normalize formation strings like '334', '3-3-4', '4 4 2', '4231' -> '3-3-4', '4-4-2', '4-2-3-1'."""
    text = raw.strip()
    if not text:
        raise ValueError("Formation cannot be empty.")

    if re.fullmatch(r"\d+", text):
        digits = [int(ch) for ch in text]
    else:
        parts = [p for p in re.split(r"[\-\s/]+", text) if p]
        if not parts or not all(p.isdigit() for p in parts):
            raise ValueError(f"Invalid formation format: {raw!r}")
        digits = [int(p) for p in parts]

    if sum(digits) != 10:
        raise ValueError(
            f"Invalid outfield formation {raw!r}: player lines {digits} sum to {sum(digits)}, expected 10."
        )
    return "-".join(str(d) for d in digits)


class MarketCategory(str, Enum):
    GOALS = "goals"
    CORNERS = "corners"
    YELLOW_CARDS = "yellow_cards"
    SHOTS = "shots"


class BetSide(str, Enum):
    OVER = "over"
    UNDER = "under"


@dataclass(frozen=True)
class TeamSetup:
    name: str
    tactic: Tactic
    formation: str

    def __post_init__(self) -> None:
        normalized = normalize_formation(self.formation)
        object.__setattr__(self, "formation", normalized)


@dataclass(frozen=True)
class MatchProfile:
    """Pre-match tactical & formation profile for a soccer fixture."""

    home: TeamSetup
    away: TeamSetup
    league: Optional[str] = None
    stake_usdc: Optional[float] = None
    event_id: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MatchProfile":
        return cls(
            home=TeamSetup(
                name=data["home_team"],
                tactic=Tactic.parse(data["home_tactic"]),
                formation=str(data["home_formation"]),
            ),
            away=TeamSetup(
                name=data["away_team"],
                tactic=Tactic.parse(data["away_tactic"]),
                formation=str(data["away_formation"]),
            ),
            league=data.get("league"),
            stake_usdc=float(data["stake_usdc"]) if data.get("stake_usdc") is not None else None,
            event_id=data.get("sportXeventId") or data.get("event_id"),
        )


@dataclass(frozen=True)
class BetSignal:
    """A concrete bet recommendation emitted by the 5-point strategy engine."""

    rule_id: int
    rule_name: str
    category: MarketCategory
    side: BetSide
    line: float
    reason: str

    @property
    def label(self) -> str:
        cat_label = {
            MarketCategory.GOALS: "Goals",
            MarketCategory.CORNERS: "Corners",
            MarketCategory.YELLOW_CARDS: "Yellow Cards",
            MarketCategory.SHOTS: "Total Shots",
        }[self.category]
        return f"{self.side.value.capitalize()} {self.line:g} {cat_label}"


@dataclass(frozen=True)
class SxMarket:
    market_hash: str
    event_id: str
    sport_id: int
    league_label: str
    team_one: str
    team_two: str
    market_type: int
    outcome_one: str
    outcome_two: str
    line: Optional[float]
    game_time: int
    status: str
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, payload: Dict[str, Any]) -> "SxMarket":
        line_val = payload.get("line")
        return cls(
            market_hash=payload["marketHash"],
            event_id=payload.get("sportXeventId", ""),
            sport_id=int(payload.get("sportId", 0)),
            league_label=payload.get("leagueLabel", ""),
            team_one=payload.get("teamOneName", ""),
            team_two=payload.get("teamTwoName", ""),
            market_type=int(payload.get("type", 0)),
            outcome_one=payload.get("outcomeOneName", ""),
            outcome_two=payload.get("outcomeTwoName", ""),
            line=float(line_val) if line_val is not None else None,
            game_time=int(payload.get("gameTime", 0)),
            status=payload.get("status", ""),
            raw=payload,
        )


@dataclass(frozen=True)
class OrderBookLevel:
    percentage_odds: int  # Scaled by 10^20
    size_base_units: int  # USDC 6 decimals

    @property
    def implied_probability(self) -> float:
        return self.percentage_odds / 10**20

    @property
    def decimal_odds(self) -> float:
        prob = self.implied_probability
        return (1.0 / prob) if prob > 0 else 0.0

    @property
    def size_usdc(self) -> float:
        return self.size_base_units / 10**6


@dataclass(frozen=True)
class OrderBookSnapshot:
    market_hash: str
    outcome_one: List[OrderBookLevel]
    outcome_two: List[OrderBookLevel]
    version: str = ""

    def best_level(self, betting_outcome_one: bool) -> Optional[OrderBookLevel]:
        levels = self.outcome_one if betting_outcome_one else self.outcome_two
        if not levels:
            return None
        # For a taker betting on an outcome, LOWER percentageOdds = HIGHER decimal odds (better payout).
        return min(levels, key=lambda lvl: lvl.percentage_odds)
