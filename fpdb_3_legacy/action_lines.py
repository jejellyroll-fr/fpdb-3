"""Named, exact and ordered action histories for the research studies (#1060).

A research study has to say *which* line it is about. "Facing a river bet" is
not a spot, it is a family of spots: the same bet means something different
after two barrels than after a checked-back turn, and pooling them answers a
question nobody asked. The query engine can express that, but not as a filter
on a stored column: what makes a line is the *order* of the actions before the
decision, and no column holds it as a value anyone aggregates by.

This module is the vocabulary: a small table of named lines, each a tuple of
:class:`LineStep` in the order they happened. The engine turns a step list into
a chain of correlated ``EXISTS`` conditions over ``HandsActions`` (see
``analytics_query``), each step pinned to a lower ``actionNo`` than the decision
being measured. Two consequences, both intended:

* a line can only name actions the actor had already seen, so a cohort defined
  with a line cannot leak future information into the population;
* a line is data. Nothing here writes SQL, and a name the table does not hold is
  refused with the names it does, so a study cannot quietly measure a line that
  means something else.

Positions are the seat names a player uses (``BTN``, ``BB``); the engine maps
them to the stored position codes, so this table stays readable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

#: The streets a line may name, in the order they are played.
STREETS: Final[tuple[str, ...]] = ("preflop", "flop", "turn", "river")

#: The action words a step may name. These are the parser spellings stored in
#: ``HandsActions.actionType``, not the model's response tokens: a line says
#: what happened, and ``bets`` is what the row says.
ACTIONS: Final[tuple[str, ...]] = ("checks", "bets", "raises", "calls", "folds")

#: The actions that make up betting, and the only ones that can sit in the gaps
#: inside a line. A fold is not one of them: another seat folding before the
#: opener is how a six-max hand reaches a heads-up flop, while a check, a bet, a
#: call or a raise changes what the spot is.
BETTING_ACTIONS: Final[tuple[str, ...]] = tuple(action for action in ACTIONS if action != "folds")

#: The seats the shipped lines name, with their stored spelling.
POSITIONS: Final[tuple[str, ...]] = ("BTN", "BB", "SB", "CO", "HJ")


@dataclass(frozen=True)
class LineStep:
    """One action of a line: on which street, by which seat, what was done.

    ``position`` is optional because a line about one player's own history does
    not have to name the other seats; when it is given, it is what makes the
    line exact in a heads-up spot, where the same street otherwise holds two
    indistinguishable actions of the same kind.
    """

    street: str
    action: str
    position: str | None = None
    exact_pot_bet: bool = False

    def __post_init__(self) -> None:
        if self.street not in STREETS:
            raise ValueError(f"Unknown line street {self.street!r}; known: {list(STREETS)}")
        if self.action not in ACTIONS:
            raise ValueError(f"Unknown line action {self.action!r}; known: {list(ACTIONS)}")
        if self.position is not None and self.position not in POSITIONS:
            raise ValueError(f"Unknown line position {self.position!r}; known: {list(POSITIONS)}")
        if self.exact_pot_bet and self.action != "bets":
            raise ValueError("an exact pot bet step must name a bet")

    def as_dict(self) -> dict[str, Any]:
        """The step as a JSON-shaped mapping, for a study definition or a log."""
        out: dict[str, Any] = {"street": self.street, "action": self.action}
        if self.position is not None:
            out["position"] = self.position
        if self.exact_pot_bet:
            out["exact_pot_bet"] = True
        return out

    def describe(self) -> str:
        """The step in poker words: ``BB checks on the flop``."""
        seat = f"{self.position} " if self.position is not None else ""
        return f"{seat}{self.action} on the {self.street}"


@dataclass(frozen=True)
class ActionLine:
    """One named line: the complete ordered history before a decision."""

    name: str
    title: str
    steps: tuple[LineStep, ...]
    strict_postflop: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("a line needs a name")
        if not self.title.strip():
            raise ValueError(f"{self.name}: a line needs a title")
        steps = tuple(self.steps)
        if not steps:
            raise ValueError(f"{self.name}: a line needs at least one step")
        if any(not isinstance(step, LineStep) for step in steps):
            raise ValueError(f"{self.name}: steps must be LineStep values")
        order = [STREETS.index(step.street) for step in steps]
        if order != sorted(order):
            # An action number increases across streets, so a line naming the
            # turn before the flop could never match. Refusing it here says so
            # where the table is written rather than as an empty result.
            raise ValueError(f"{self.name}: steps must follow the street order {list(STREETS)}")
        object.__setattr__(self, "steps", steps)

    def describe(self) -> str:
        """The whole line in poker words, in the order it happened."""
        return ", then ".join(step.describe() for step in self.steps)

    def as_dict(self) -> dict[str, Any]:
        """The line as a JSON-shaped mapping."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.describe(),
            "steps": [step.as_dict() for step in self.steps],
        }


# The building blocks the shipped lines are composed from. They are private:
# a study names a complete line, and a name that is only a prefix of one would
# be a population nobody declared.
_PREFLOP_BTN_RAISES_BB_CALLS: Final = (
    LineStep("preflop", "raises", "BTN"),
    LineStep("preflop", "calls", "BB"),
)
_FLOP_BB_CHECKS_BTN_BETS_BB_CALLS: Final = (
    LineStep("flop", "checks", "BB"),
    LineStep("flop", "bets", "BTN"),
    LineStep("flop", "calls", "BB"),
)
_TURN_BB_CHECKS_BTN_BETS_BB_CALLS: Final = (
    LineStep("turn", "checks", "BB"),
    LineStep("turn", "bets", "BTN"),
    LineStep("turn", "calls", "BB"),
)
_TURN_BB_CHECKS_BTN_CHECKS: Final = (
    LineStep("turn", "checks", "BB"),
    LineStep("turn", "checks", "BTN"),
)
_RIVER_BB_CHECKS: Final = (LineStep("river", "checks", "BB"),)
_RIVER_BB_BETS: Final = (LineStep("river", "bets", "BB"),)
_RIVER_BTN_BETS: Final = (LineStep("river", "bets", "BTN"),)

# Two barrels: the flop and the turn were both bet and called, so the river
# arrives with a pot two barrels deep and the big blind first to act.
_TWO_BARRELS: Final = (
    _PREFLOP_BTN_RAISES_BB_CALLS + _FLOP_BB_CHECKS_BTN_BETS_BB_CALLS + _TURN_BB_CHECKS_BTN_BETS_BB_CALLS
)
# One barrel and a checked-back turn: the alternative line the river studies
# keep apart, because the pot is smaller and the button's range is capped.
_BARREL_THEN_CHECKBACK: Final = (
    _PREFLOP_BTN_RAISES_BB_CALLS + _FLOP_BB_CHECKS_BTN_BETS_BB_CALLS + _TURN_BB_CHECKS_BTN_CHECKS
)
_CHECKED_THROUGH: Final = _PREFLOP_BTN_RAISES_BB_CALLS + (
    LineStep("flop", "checks", "BB"),
    LineStep("flop", "checks", "BTN"),
    *_TURN_BB_CHECKS_BTN_CHECKS,
)

_LINES: Final[tuple[ActionLine, ...]] = (
    ActionLine(
        name="srp_btn_open_bb_call",
        title="BTN opened and BB called",
        steps=_PREFLOP_BTN_RAISES_BB_CALLS,
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_raised",
        title="BTN opened",
        steps=(_PREFLOP_BTN_RAISES_BB_CALLS[0],),
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_flop_checked",
        title="SRP BTN vs BB, BB checked the flop",
        steps=_PREFLOP_BTN_RAISES_BB_CALLS + (LineStep("flop", "checks", "BB"),),
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_flop_checkthrough",
        title="SRP BTN vs BB, flop checked through",
        steps=_PREFLOP_BTN_RAISES_BB_CALLS + (
            LineStep("flop", "checks", "BB"),
            LineStep("flop", "checks", "BTN"),
        ),
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_checks_through",
        title="SRP BTN vs BB, flop and turn checked through",
        steps=_CHECKED_THROUGH,
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_checks_through_bb_checked",
        title="SRP BTN vs BB, two checked streets, BB checked the river",
        steps=_CHECKED_THROUGH + _RIVER_BB_CHECKS,
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_checks_through_bb_checked_btn_bet",
        title="SRP BTN vs BB, two checked streets, BB checked and BTN bet pot",
        steps=_CHECKED_THROUGH + _RIVER_BB_CHECKS + (LineStep("river", "bets", "BTN", exact_pot_bet=True),),
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_checks_through_bb_bet",
        title="SRP BTN vs BB, two checked streets, BB led pot",
        steps=_CHECKED_THROUGH + (LineStep("river", "bets", "BB", exact_pot_bet=True),),
        strict_postflop=True,
    ),
    ActionLine(
        name="srp_btn_two_barrels",
        title="SRP BTN vs BB, bet flop and turn, BB called both",
        steps=_TWO_BARRELS,
    ),
    ActionLine(
        name="srp_btn_two_barrels_bb_checked",
        title="SRP BTN vs BB, two barrels, BB checked the river",
        steps=_TWO_BARRELS + _RIVER_BB_CHECKS,
    ),
    ActionLine(
        name="srp_btn_two_barrels_bb_checked_btn_bet",
        title="SRP BTN vs BB, two barrels, BB checked and BTN bet the river",
        steps=_TWO_BARRELS + _RIVER_BB_CHECKS + _RIVER_BTN_BETS,
    ),
    ActionLine(
        name="srp_btn_two_barrels_bb_bet",
        title="SRP BTN vs BB, two barrels, BB led the river",
        steps=_TWO_BARRELS + _RIVER_BB_BETS,
    ),
    ActionLine(
        name="srp_btn_flop_barrel_turn_checkback",
        title="SRP BTN vs BB, bet flop, checked back the turn",
        steps=_BARREL_THEN_CHECKBACK,
    ),
    ActionLine(
        name="srp_btn_flop_barrel_turn_checkback_bb_checked",
        title="SRP BTN vs BB, bet flop, checked back the turn, BB checked the river",
        steps=_BARREL_THEN_CHECKBACK + _RIVER_BB_CHECKS,
    ),
    ActionLine(
        name="srp_btn_flop_barrel_turn_checkback_bb_bet",
        title="SRP BTN vs BB, bet flop, checked back the turn, BB led the river",
        steps=_BARREL_THEN_CHECKBACK + _RIVER_BB_BETS,
    ),
)

#: The shipped lines, by name.
ACTION_LINES: Final[dict[str, ActionLine]] = {line.name: line for line in _LINES}

if len(ACTION_LINES) != len(_LINES):  # pragma: no cover - a table literal, checked once
    raise ValueError("action line names must be unique")


def line_names() -> tuple[str, ...]:
    """Every shipped line name, in declaration order."""
    return tuple(ACTION_LINES)


def action_line(name: str) -> ActionLine:
    """One line by name, refusing an unknown name with the ones that exist."""
    try:
        return ACTION_LINES[str(name)]
    except KeyError:
        raise KeyError(f"Unknown action line {name!r}; known: {list(ACTION_LINES)}") from None


def describe_line(name: str) -> str:
    """One line in poker words, for a control or a plain-language summary."""
    return action_line(name).title


__all__ = [
    "ACTIONS",
    "ACTION_LINES",
    "POSITIONS",
    "STREETS",
    "ActionLine",
    "LineStep",
    "action_line",
    "describe_line",
    "line_names",
]
