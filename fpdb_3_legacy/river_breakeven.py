"""The sizing-only breakeven of a pure bluff, as arithmetic (#1060).

A bet of ``B`` into a pot of ``P`` risks ``B`` to win ``P``. If the bettor's hand
can only win by making the opponent fold, the bet wins money exactly when the
opponent folds more often than ``B / (P + B)`` -- one division, no poker. Written
as a fraction of the pot (``s = B / P``) that is ``s / (1 + s)``: half pot needs
one fold in three, pot needs one in two.

That number is a **mathematical reference, not advice**. It says nothing about
whether betting is good: it ignores what the bettor's range is, what the
opponent's range is, what happens when the bet is called, and everything about
the betting that came before. It is not a GTO frequency, and reading it as one
turns a division into a recommendation this project does not make. Every
reader of a reference carries :data:`REFERENCE_LABEL` so the screen cannot show
the number without the sentence.

An *imported* reference -- somebody else's solved frequency, say -- is a
different object with a different obligation: it is a claim about a policy, so
it needs the policy it describes and where it came from, and
:class:`ImportedReference` refuses to exist without both. Observed rates and
imported references are never merged: the first is what the population did, the
second is what a model said, and a display that mixes them has stopped being
evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .sizing_buckets import DEFAULT_BUCKETS, BucketConfig

#: The sentence that must travel with every reference this module produces.
REFERENCE_LABEL: Final = (
    "mathematical reference for a pure bluff only: not a recommendation, "
    "not a solver frequency and not a claim about any range"
)

#: The basis points a fraction of the pot corresponds to (1% of pot is 100bp).
BP_PER_UNIT: Final = 10_000


@dataclass(frozen=True)
class BreakevenReference:
    """The fold frequency a pure bluff needs at one size, and what it rests on."""

    sizing_bp: int
    breakeven_bp: int
    source: str

    @property
    def sizing_fraction(self) -> float:
        """The bet as a fraction of the pot."""
        return self.sizing_bp / BP_PER_UNIT

    @property
    def breakeven_fraction(self) -> float:
        """The fraction of folds the bet needs to break even."""
        return self.breakeven_bp / BP_PER_UNIT

    def as_text(self) -> str:
        """The reference in one line, with the sentence that bounds it."""
        return (
            f"bet {self.sizing_fraction * 100:.1f}% pot needs "
            f"{self.breakeven_fraction * 100:.1f}% folds to break even ({self.source})"
        )

    def as_dict(self) -> dict[str, object]:
        """The reference as a JSON-shaped mapping."""
        return {
            "sizing_bp": self.sizing_bp,
            "breakeven_bp": self.breakeven_bp,
            "breakeven_fraction": self.breakeven_fraction,
            "source": self.source,
            "label": REFERENCE_LABEL,
        }


def bluff_breakeven_bp(sizing_bp: int) -> int | None:
    """The fold frequency a pure bluff needs, in basis points of the pot.

    ``None`` for a size of zero: there is no bluff to price when nothing was
    bet, which is a different statement from "needs 0% folds".
    """
    if sizing_bp <= 0:
        return None
    return round(sizing_bp * BP_PER_UNIT / (BP_PER_UNIT + sizing_bp))


def reference_for_sizing(sizing_bp: int) -> BreakevenReference | None:
    """One size as a reference, or ``None`` when there is no size to price."""
    breakeven = bluff_breakeven_bp(sizing_bp)
    if breakeven is None:
        return None
    return BreakevenReference(sizing_bp=sizing_bp, breakeven_bp=breakeven, source="sizing only")


@dataclass(frozen=True)
class BucketReference:
    """The breakeven span of one sizing bucket: its two ends, priced.

    A bucket is a range, so the reference is a range too: a bet anywhere in
    ``50-66`` needs between the breakeven of 50% and the breakeven of 66%. The
    upper end is ``None`` for the open-ended last bucket, which has no largest
    size to price.
    """

    bucket: str
    low: BreakevenReference
    high: BreakevenReference | None

    def as_text(self) -> str:
        """The span in one line, with the sentence that bounds it."""
        text = self.low.as_text()
        if self.high is not None:
            text += f" to {self.high.breakeven_fraction * 100:.1f}%"
        return text


def bucket_reference(bucket: str, config: BucketConfig = DEFAULT_BUCKETS) -> BucketReference | None:
    """The breakeven span of one bucket label, or ``None`` for an unknown label."""
    if bucket not in config.labels:
        return None
    index = config.labels.index(bucket)
    lower = 1 if index == 0 else config.upper_bounds_bp[index - 1]
    low = reference_for_sizing(lower)
    if low is None:  # pragma: no cover - the first bucket starts at 1bp
        return None
    upper = config.upper_bounds_bp[index] if index < len(config.upper_bounds_bp) else None
    high = reference_for_sizing(upper) if upper is not None else None
    return BucketReference(bucket=bucket, low=low, high=high)


def bucket_references(config: BucketConfig = DEFAULT_BUCKETS) -> tuple[BucketReference, ...]:
    """Every bucket of a sizing scale, priced at its two ends."""
    return tuple(
        reference for bucket in config.labels if (reference := bucket_reference(bucket, config)) is not None
    )


@dataclass(frozen=True)
class ImportedReference:
    """Somebody else's frequency, with the policy it describes and its origin.

    Three fields are required and none has a default, because a solved frequency
    without its node is a number from nowhere. ``policy_context`` says what the
    policy was a policy *of* -- the spot, the stack depth, the rake, the sizings
    it allowed -- and ``provenance`` says where the numbers came from.
    """

    label: str
    fold_frequency_bp: int
    policy_context: str
    provenance: str

    def __post_init__(self) -> None:
        for name in ("label", "policy_context", "provenance"):
            if not str(getattr(self, name)).strip():
                raise ValueError(
                    f"an imported reference needs a non-empty {name}: a frequency without "
                    "the policy it describes, and where it came from, is not evidence",
                )
        if not 0 <= self.fold_frequency_bp <= BP_PER_UNIT:
            raise ValueError(
                f"a fold frequency is between 0 and {BP_PER_UNIT} basis points, "
                f"not {self.fold_frequency_bp}",
            )

    def as_dict(self) -> dict[str, object]:
        """The imported reference as a JSON-shaped mapping, provenance included."""
        return {
            "label": self.label,
            "fold_frequency_bp": self.fold_frequency_bp,
            "policy_context": self.policy_context,
            "provenance": self.provenance,
            "imported": True,
        }


__all__ = [
    "BP_PER_UNIT",
    "REFERENCE_LABEL",
    "BreakevenReference",
    "BucketReference",
    "ImportedReference",
    "bluff_breakeven_bp",
    "bucket_reference",
    "bucket_references",
    "reference_for_sizing",
]
