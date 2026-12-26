"""Stable source identities for statistical decisions.

Action numbers are the one-based global numbers stored in HandsActions,
including forced posts. Street names are normalized by the producer. Facts
such as the facing actor and eligibility are deliberately not identity fields.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceDecisionId:
    room: str
    hand: str
    variant: str
    seat: int
    street: str
    source_action: int

    def for_statistic(self, statistic: str, rule_version: str) -> DecisionId:
        """Identify one statistical interpretation of this source action."""
        return DecisionId(
            self.room, self.hand, self.variant, self.seat, self.street,
            self.source_action, statistic, rule_version,
        )


@dataclass(frozen=True)
class DecisionId(SourceDecisionId):  # pylint: disable=too-many-instance-attributes
    statistic: str
    rule_version: str
